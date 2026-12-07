#!/usr/bin/env python3
"""Automação de leitura do Sistema Acessórias (API REST).

Somente consultas (GET). Sem dependências externas: apenas a biblioteca padrão.

Token: variável de ambiente ACESSORIAS_TOKEN, ou arquivo .env ao lado deste
script (ACESSORIAS_TOKEN=...). Nunca versione o token.

Exemplos:
    python3 acessorias.py empresas --detalhes
    python3 acessorias.py empresa 12.345.678/0001-90 --detalhes
    python3 acessorias.py entregas --inicio 2026-12-01 --fim 2026-12-31 --situacao pending
    python3 acessorias.py processos --status A
    python3 acessorias.py solicitacoes --status A
    python3 acessorias.py boletos --venc-ini 2026-12-01 --venc-fim 2026-12-31
    python3 acessorias.py tudo                 # exporta tudo para ./saida
    python3 acessorias.py sync                 # só o que mudou desde a última execução
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import deque
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_URL = "https://api.acessorias.com"
AQUI = Path(__file__).resolve().parent
LIMITE_POR_MINUTO = 95  # a API permite 100/min (janela deslizante)


# --------------------------------------------------------------------------- #
# Cliente
# --------------------------------------------------------------------------- #
class ErroAcessorias(RuntimeError):
    pass


def so_digitos(cnpj: str) -> str:
    """CNPJ/CPF só com dígitos: com máscara (barra) a API responde 404."""
    return re.sub(r"\D", "", cnpj)


def carregar_token() -> str:
    token = os.environ.get("ACESSORIAS_TOKEN", "").strip()
    env = AQUI / ".env"
    if not token and env.exists():
        for linha in env.read_text(encoding="utf-8").splitlines():
            chave, _, valor = linha.partition("=")
            if chave.strip() == "ACESSORIAS_TOKEN":
                token = valor.strip().strip('"').strip("'")
    if not token:
        sys.exit("Defina ACESSORIAS_TOKEN (variável de ambiente ou arquivo acessorias/.env).")
    return token


class Acessorias:
    def __init__(self, token: str, timeout: int = 60):
        self.token = token
        self.timeout = timeout
        self._chamadas: deque[float] = deque()

    # Respeita o limite de requisições por minuto.
    def _aguardar_vaga(self) -> None:
        agora = time.monotonic()
        while self._chamadas and agora - self._chamadas[0] > 60:
            self._chamadas.popleft()
        if len(self._chamadas) >= LIMITE_POR_MINUTO:
            time.sleep(60 - (agora - self._chamadas[0]) + 0.5)
        self._chamadas.append(time.monotonic())

    def get(self, caminho: str, params: dict | None = None):
        """GET em BASE_URL/caminho. Params com valor True viram flags (?obligations)."""
        partes = []
        for k, v in (params or {}).items():
            if v is None or v is False or v == "":
                continue
            if v is True:
                partes.append(urllib.parse.quote(k))
            else:
                partes.append(f"{urllib.parse.quote(k)}={urllib.parse.quote(str(v), safe=',')}")
        url = f"{BASE_URL}/{caminho.lstrip('/')}"
        if partes:
            url += "?" + "&".join(partes)

        for tentativa in range(5):
            self._aguardar_vaga()
            req = urllib.request.Request(url, headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/json",
                "User-Agent": "acessorias-leitura/1.0",
            })
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    if r.status == 204:
                        return []
                    corpo = r.read().decode("utf-8")
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    espera = int(e.headers.get("Retry-After") or 0) or 2 ** (tentativa + 2)
                    time.sleep(espera)
                    continue
                if e.code == 404:
                    return []
                if e.code == 401:
                    raise ErroAcessorias("401: token inválido ou ausente.") from None
                raise ErroAcessorias(f"HTTP {e.code} em {caminho}") from None
            except (urllib.error.URLError, TimeoutError) as e:
                if tentativa == 4:
                    raise ErroAcessorias(f"Falha de rede em {caminho}: {e}") from None
                time.sleep(2 ** (tentativa + 1))
                continue

            if not corpo.strip():
                return []
            dados = json.loads(corpo)
            # Erros de negócio vêm com HTTP 200 e a chave "Erro".
            if isinstance(dados, dict) and "Erro" in dados:
                raise ErroAcessorias(f"{caminho}: {dados['Erro']}")
            return dados
        raise ErroAcessorias(f"Limite de tentativas excedido em {caminho}")

    def paginar(self, caminho: str, params: dict | None = None, max_paginas: int = 10_000):
        """Percorre Pagina=1,2,... até vir uma lista vazia."""
        todos = []
        for pagina in range(1, max_paginas + 1):
            lote = self.get(caminho, {**(params or {}), "Pagina": pagina})
            if isinstance(lote, dict):
                lote = [lote]
            if not lote:
                break
            todos.extend(lote)
        return todos

    # ---- Endpoints de consulta ------------------------------------------- #
    def empresas(self, ativa=None, desde=None, detalhes=False):
        return self.paginar("companies/ListAll", {
            "ativa": ativa, "DtLastDH": desde,
            "obligations": detalhes, "departments": detalhes, "contacts": detalhes,
            "stateRegistrations": detalhes, "registrationData": detalhes,
        })

    def empresa(self, cnpj, detalhes=True):
        return self.get(f"companies/{so_digitos(cnpj)}", {
            "obligations": detalhes, "departments": detalhes, "contacts": detalhes,
            "stateRegistrations": detalhes, "registrationData": detalhes,
        })

    def entregas(self, inicio, fim, cnpj="ListAll", desde=None, situacao=None,
                 departamentos=None, config=True, comentarios=False):
        if cnpj == "ListAll" and not desde:
            # A API exige DtLastDH (hoje ou ontem) quando se usa ListAll.
            desde = (date.today() - timedelta(days=1)).isoformat() + " 00:00:00"
        alvo = cnpj if cnpj == "ListAll" else so_digitos(cnpj)
        return self.paginar(f"deliveries/{alvo}/", {
            "DtInitial": inicio, "DtFinal": fim, "DtLastDH": desde,
            "situation": situacao, "department_id": departamentos,
            "config": config, "comments": comentarios,
        })

    def processos(self, status=None, nome=None, desde=None, inicio_ini=None, inicio_fim=None):
        return self.paginar("processes/ListAll/", {
            "ProcStatus": status, "ProcNome": nome, "DtLastDH": desde,
            "ProcInicioIni": inicio_ini, "ProcInicioFim": inicio_fim,
        })

    def processo(self, proc_id):
        return self.get(f"processes/{proc_id}/")

    def solicitacoes(self, status=None, tipo=None, abertura_ini=None, abertura_fim=None,
                     ult_at_ini=None, ult_at_fim=None):
        return self.paginar("requests/ListAll", {
            "SolStatus": status, "SolTipo": tipo,
            "SolAberturaIni": abertura_ini, "SolAberturaFim": abertura_fim,
            "SolUltAtIni": ult_at_ini, "SolUltAtFim": ult_at_fim,
        })

    def boletos(self, cnpj="Geral", **filtros):
        alvo = cnpj if cnpj == "Geral" else so_digitos(cnpj)
        return self.paginar(f"invoices/{alvo}/", filtros)

    def usuarios(self):
        return self.paginar("users/ListAll")

    def departamentos(self):
        return self.paginar("departments/ListAll")

    def tags(self, com_empresas=False):
        return self.paginar("tags/ListAll", {"companies": com_empresas})

    def grupos(self):
        return self.get("company_groups/ListAll")

    def matrizes(self):
        return self.paginar("matrices/ListAll")


# --------------------------------------------------------------------------- #
# Saída
# --------------------------------------------------------------------------- #
def _achatar(item: dict) -> dict:
    """Para CSV: listas/dicionários aninhados viram texto JSON."""
    return {k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v)
            for k, v in item.items()}


def _entregas_em_linhas(dados: list) -> list:
    """Uma linha por entrega, com os dados da empresa repetidos."""
    linhas = []
    for emp in dados:
        for ent in emp.get("Entregas", []) or []:
            linha = {"EmpID": emp.get("ID"), "CNPJ": emp.get("Identificador"),
                     "Razao": emp.get("Razao")}
            linha.update({k: v for k, v in ent.items() if k != "Config"})
            for k, v in (ent.get("Config") or {}).items():
                linha[f"Config.{k}"] = v
            linhas.append(linha)
    return linhas


def salvar(nome: str, dados, pasta: Path, formato: str) -> None:
    pasta.mkdir(parents=True, exist_ok=True)
    if formato in ("json", "ambos"):
        arq = pasta / f"{nome}.json"
        arq.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"  -> {arq}")
    if formato in ("csv", "ambos"):
        if nome.startswith("entregas"):
            linhas = _entregas_em_linhas(dados if isinstance(dados, list) else [dados])
        else:
            linhas = dados
        if isinstance(linhas, dict):
            linhas = [linhas]
        linhas = [_achatar(l) for l in linhas if isinstance(l, dict)]
        arq = pasta / f"{nome}.csv"
        campos: list[str] = []
        for l in linhas:
            campos += [c for c in l if c not in campos]
        with arq.open("w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig abre certo no Excel
            w = csv.DictWriter(f, fieldnames=campos, delimiter=";")
            w.writeheader()
            w.writerows(linhas)
        print(f"  -> {arq}")


def contar(nome: str, dados) -> str:
    if nome.startswith("entregas"):
        lista = dados if isinstance(dados, list) else [dados]
        n = sum(len(e.get("Entregas") or []) for e in lista if isinstance(e, dict))
        return f"{n} entrega(s) em {len(lista)} empresa(s)"
    return f"{len(dados) if isinstance(dados, list) else 1} registro(s)"


# --------------------------------------------------------------------------- #
# Linha de comando
# --------------------------------------------------------------------------- #
def mes_atual() -> tuple[str, str]:
    hoje = date.today()
    ini = hoje.replace(day=1)
    fim = (ini + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return ini.isoformat(), fim.isoformat()


def main(argv=None) -> int:
    ini_mes, fim_mes = mes_atual()
    p = argparse.ArgumentParser(description="Leitura de dados do Sistema Acessórias")
    p.add_argument("--saida", default=str(AQUI / "saida"), help="pasta de saída")
    p.add_argument("--formato", choices=["json", "csv", "ambos"], default="ambos")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("empresas", help="lista todas as empresas")
    s.add_argument("--ativa", choices=["S", "N"])
    s.add_argument("--desde", help="só alteradas após (YYYY-MM-DD HH:MM:SS)")
    s.add_argument("--detalhes", action="store_true",
                   help="inclui obrigações, departamentos, contatos, IEs e regime")

    s = sub.add_parser("empresa", help="uma empresa pelo CNPJ/CPF")
    s.add_argument("cnpj")
    s.add_argument("--detalhes", action="store_true")

    s = sub.add_parser("entregas", help="entregas/obrigações (prazos)")
    s.add_argument("--cnpj", default="ListAll")
    s.add_argument("--inicio", default=ini_mes, help=f"prazo inicial (padrão {ini_mes})")
    s.add_argument("--fim", default=fim_mes, help=f"prazo final (padrão {fim_mes})")
    s.add_argument("--desde", help="alteradas após (obrigatório p/ ListAll: hoje ou ontem)")
    s.add_argument("--situacao", help="pending,read,delivered")
    s.add_argument("--departamentos", help="IDs separados por vírgula")
    s.add_argument("--comentarios", action="store_true")

    s = sub.add_parser("processos", help="processos")
    s.add_argument("--id")
    s.add_argument("--status", help="A,C,S,D,P,W,X")
    s.add_argument("--nome")
    s.add_argument("--desde")

    s = sub.add_parser("solicitacoes", help="solicitações")
    s.add_argument("--status", help="A=Nova, P=Resolvendo, F=Finalizada, C=Cliente")
    s.add_argument("--tipo", help="I ou E")
    s.add_argument("--abertura-ini")
    s.add_argument("--abertura-fim")

    s = sub.add_parser("boletos", help="boletos/faturas")
    s.add_argument("--cnpj", default="Geral")
    s.add_argument("--venc-ini", default=ini_mes)
    s.add_argument("--venc-fim", default=fim_mes)
    s.add_argument("--status", help="P, Q ou C")
    s.add_argument("--fatura", action="store_true", help="inclui itens da fatura")

    for nome in ("usuarios", "departamentos", "tags", "grupos", "matrizes"):
        sub.add_parser(nome, help=f"lista {nome}")

    sub.add_parser("tudo", help="exporta cadastros, processos, solicitações e boletos do mês")
    sub.add_parser("sync", help="incremental: só o que mudou desde a última execução")

    a = p.parse_args(argv)
    api = Acessorias(carregar_token())
    pasta = Path(a.saida)
    resultados: dict[str, object] = {}

    try:
        if a.cmd == "empresas":
            resultados["empresas"] = api.empresas(a.ativa, a.desde, a.detalhes)
        elif a.cmd == "empresa":
            resultados["empresa_" + so_digitos(a.cnpj)] = api.empresa(a.cnpj, a.detalhes)
        elif a.cmd == "entregas":
            resultados["entregas"] = api.entregas(a.inicio, a.fim, a.cnpj, a.desde, a.situacao,
                                                  a.departamentos, True, a.comentarios)
        elif a.cmd == "processos":
            resultados["processos"] = (api.processo(a.id) if a.id
                                       else api.processos(a.status, a.nome, a.desde))
        elif a.cmd == "solicitacoes":
            resultados["solicitacoes"] = api.solicitacoes(a.status, a.tipo, a.abertura_ini, a.abertura_fim)
        elif a.cmd == "boletos":
            resultados["boletos"] = api.boletos(a.cnpj, VIni=a.venc_ini, VFim=a.venc_fim,
                                                bStatus=a.status, bltFat="S" if a.fatura else None)
        elif a.cmd in ("usuarios", "departamentos", "tags", "grupos", "matrizes"):
            resultados[a.cmd] = getattr(api, a.cmd)()
        elif a.cmd == "tudo":
            for nome in ("departamentos", "usuarios", "tags", "grupos", "matrizes"):
                resultados[nome] = getattr(api, nome)()
            resultados["empresas"] = api.empresas(detalhes=True)
            resultados["processos"] = api.processos()
            resultados["solicitacoes"] = api.solicitacoes()
            resultados["boletos"] = api.boletos(VIni=ini_mes, VFim=fim_mes, bltFat="S")
        elif a.cmd == "sync":
            resultados.update(sincronizar(api))
    except ErroAcessorias as e:
        print(f"Erro: {e}", file=sys.stderr)
        return 1

    for nome, dados in resultados.items():
        print(f"{nome}: {contar(nome, dados)}")
        salvar(nome, dados, pasta, a.formato)
    return 0


def sincronizar(api: Acessorias) -> dict:
    """Busca só o que mudou desde a última execução (estado em .sync_estado.json)."""
    estado_arq = AQUI / ".sync_estado.json"
    estado = json.loads(estado_arq.read_text()) if estado_arq.exists() else {}
    # Horário de Brasília, com 10 min de sobreposição para não perder alterações.
    agora_dt = datetime.now(ZoneInfo("America/Sao_Paulo")).replace(tzinfo=None)
    agora = (agora_dt - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S")
    ontem = (agora_dt.date() - timedelta(days=1)).isoformat() + " 00:00:00"
    ultimo = estado.get("ultimo")

    r: dict[str, object] = {}
    r["empresas_alteradas"] = (api.empresas(desde=ultimo, detalhes=True) if ultimo
                               else api.empresas(detalhes=True))
    r["processos_alterados"] = api.processos(desde=ultimo) if ultimo else api.processos()
    # Entregas via ListAll só aceitam DtLastDH de hoje ou ontem.
    desde_ent = max(ultimo, ontem) if ultimo else ontem
    hoje = agora_dt.date()
    r["entregas_alteradas"] = api.entregas((hoje - timedelta(days=365)).isoformat(),
                                           (hoje + timedelta(days=365)).isoformat(),
                                           desde=desde_ent)
    dia = (ultimo or agora)[:10]
    r["solicitacoes_alteradas"] = api.solicitacoes(ult_at_ini=dia, ult_at_fim=hoje.isoformat())

    estado_arq.write_text(json.dumps({"ultimo": agora}))
    return r


if __name__ == "__main__":
    sys.exit(main())
