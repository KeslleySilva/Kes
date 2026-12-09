#!/usr/bin/env python3
"""Baixa os documentos (anexos/guias) das entregas do Acessórias.

Os arquivos são organizados assim:
    saida/documentos/<CNPJ> - <Razão>/<competência AAAA-MM>/<obrigação>/<arquivo original>
e um índice (indice.csv) lista tudo o que foi baixado.

Exemplos:
    python3 documentos.py --cnpj 53.935.288/0001-52                  # mês atual
    python3 documentos.py --cnpj 53935288000152 --inicio 2026-11-01 --fim 2026-11-30
    python3 documentos.py --todas --obrigacao "DAS"                   # todas as empresas ativas
    python3 documentos.py --todas --listar                            # só lista, não baixa

Arquivos já baixados são pulados. Os links da API expiram (60 min por padrão),
por isso cada execução pede links novos.
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from acessorias import AQUI, Acessorias, ErroAcessorias, carregar_token, mes_atual, so_digitos


def limpar(nome: str, max_len: int = 80) -> str:
    """Nome seguro para pasta/arquivo (sem / \\ : * ? etc.)."""
    nome = unicodedata.normalize("NFC", nome or "").strip()
    nome = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "-", nome)
    nome = re.sub(r"\s+", " ", nome).strip(" .-")
    return nome[:max_len] or "sem-nome"


def nome_do_arquivo(headers, padrao: str) -> str:
    cd = headers.get("Content-Disposition") or ""
    m = re.search(r"filename\*=(?:UTF-8'')?([^;]+)", cd, re.I)
    if m:
        return limpar(urllib.parse.unquote(m.group(1).strip('"')), 150)
    m = re.search(r'filename="?([^";]+)"?', cd, re.I)
    if m:
        bruto = m.group(1)
        try:  # alguns servidores mandam UTF-8 lido como latin-1
            bruto = bruto.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
        return limpar(bruto, 150)
    return padrao


def baixar(url: str, pasta: Path, padrao: str) -> tuple[Path | None, str]:
    for tentativa in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "acessorias-leitura/1.0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                nome = nome_do_arquivo(r.headers, padrao)
                destino = pasta / nome
                if destino.exists():
                    return destino, "já existia"
                pasta.mkdir(parents=True, exist_ok=True)
                tmp = destino.with_suffix(destino.suffix + ".parcial")
                with tmp.open("wb") as f:
                    while bloco := r.read(1 << 16):
                        f.write(bloco)
                tmp.replace(destino)
                return destino, "baixado"
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(2 ** (tentativa + 1))
                continue
            return None, f"HTTP {e.code}"
        except (urllib.error.URLError, TimeoutError) as e:
            if tentativa == 3:
                return None, f"falha de rede: {e}"
            time.sleep(2 ** (tentativa + 1))
    return None, "tentativas esgotadas"


def main(argv=None) -> int:
    ini, fim = mes_atual()
    p = argparse.ArgumentParser(description="Baixa os documentos das entregas do Acessórias")
    alvo = p.add_mutually_exclusive_group(required=True)
    alvo.add_argument("--cnpj", nargs="+", help="um ou mais CNPJ/CPF")
    alvo.add_argument("--todas", action="store_true", help="todas as empresas ativas")
    p.add_argument("--inicio", default=ini, help=f"prazo inicial (padrão {ini})")
    p.add_argument("--fim", default=fim, help=f"prazo final (padrão {fim})")
    p.add_argument("--obrigacao", help="filtra pelo nome da obrigação (contém, sem diferenciar maiúsculas)")
    p.add_argument("--listar", action="store_true", help="só lista os documentos, sem baixar")
    p.add_argument("--saida", default=str(AQUI / "saida" / "documentos"))
    a = p.parse_args(argv)

    api = Acessorias(carregar_token())
    raiz = Path(a.saida)
    try:
        if a.todas:
            empresas = [(so_digitos(e["Identificador"]), e.get("Razao", ""))
                        for e in api.empresas(ativa="S") if e.get("Identificador")]
        else:
            empresas = [(so_digitos(c), "") for c in a.cnpj]
    except ErroAcessorias as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 1

    filtro = (a.obrigacao or "").lower()
    linhas, total, baixados = [], 0, 0
    for i, (cnpj, razao) in enumerate(empresas, 1):
        try:
            paginas = api.paginar(f"deliveries/{cnpj}/", {
                "DtInitial": a.inicio, "DtFinal": a.fim,
                "attachments": "S",      # links com validade maior
                "attachmentsId": True,
            })
        except ErroAcessorias as e:
            print(f"  aviso {cnpj}: {e}", file=sys.stderr)
            continue
        for pag in paginas:
            razao = razao or pag.get("Razao", "")
            pasta_emp = raiz / limpar(f"{so_digitos(pag.get('Identificador') or cnpj)} - {razao}")
            for ent in pag.get("Entregas") or []:
                links = ent.get("Anexos") or []
                if not links or (filtro and filtro not in (ent.get("Nome") or "").lower()):
                    continue
                ids = ent.get("AnexosIDs") or [""] * len(links)
                comp = (ent.get("EntCompetencia") or ent.get("EntDtPrazo") or "")[:7] or "sem-competencia"
                for url, anx_id in zip(links, ids):
                    total += 1
                    linha = {"CNPJ": pag.get("Identificador", cnpj), "Empresa": razao,
                             "Obrigacao": ent.get("Nome"), "Competencia": comp,
                             "Prazo": ent.get("EntDtPrazo"), "Entrega": ent.get("EntDtEntrega"),
                             "Status": ent.get("Status"), "AnexoID": anx_id, "Arquivo": "", "Resultado": ""}
                    if a.listar:
                        linha["Resultado"] = "listado"
                    else:
                        padrao = limpar(f"{ent.get('Nome')} {comp} {anx_id}") + ".pdf"
                        destino, res = baixar(url, pasta_emp / comp / limpar(ent.get("Nome") or "Outros"), padrao)
                        linha["Arquivo"] = str(destino.relative_to(raiz)) if destino else ""
                        linha["Resultado"] = res
                        baixados += res == "baixado"
                        print(f"  [{res}] {linha['CNPJ']} · {ent.get('Nome')} · {comp}"
                              + (f" -> {destino.name}" if destino else ""))
                    linhas.append(linha)
        if a.todas and i % 20 == 0:
            print(f"{i}/{len(empresas)} empresas verificadas, {total} documentos", flush=True)

    raiz.mkdir(parents=True, exist_ok=True)
    indice = raiz / "indice.csv"
    with indice.open("w", newline="", encoding="utf-8-sig") as f:
        campos = ["CNPJ", "Empresa", "Obrigacao", "Competencia", "Prazo", "Entrega",
                  "Status", "AnexoID", "Arquivo", "Resultado"]
        w = csv.DictWriter(f, fieldnames=campos, delimiter=";")
        w.writeheader()
        w.writerows(linhas)
    print(f"\n{total} documento(s) encontrados, {baixados} baixado(s) agora. Índice: {indice}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
