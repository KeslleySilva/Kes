#!/usr/bin/env python3
"""Dashboard de entregas do Acessórias (estilo WorkMonitor).

Busca as entregas (prazos) de todas as empresas ativas, do 1º dia do mês anterior
até o fim do mês atual, e gera um HTML autossuficiente com:
  - % de entregas realizadas no Dia / Semana / Mês (navegável);
  - distribuição por situação e atividade por dia;
  - ranking por colaborador, agrupado por departamento.

Uso:
    python3 dashboard.py                 # busca na API (~10-20 min) e gera o HTML
    python3 dashboard.py --cache         # só regera o HTML com os dados já baixados
    python3 dashboard.py --meses 3       # janela maior (mais requisições)
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from acessorias import AQUI, Acessorias, ErroAcessorias, carregar_token, so_digitos

SAIDA = AQUI / "saida"
CACHE = SAIDA / "dashboard_dados.json"
MODELO = AQUI / "dashboard_template.html"
HTML = SAIDA / "dashboard.html"
TZ = ZoneInfo("America/Sao_Paulo")


def classificar(status: str) -> str:
    """Agrupa os status do Acessórias em categorias do dashboard."""
    s = (status or "").lower()
    if s.startswith("dispens"):
        return "dispensada"
    if s.startswith("ent"):
        if "atras" in s or "multa" in s:
            return "entregue_atraso"
        return "entregue"
    if "atras" in s:
        return "atrasada"
    return "pendente"


def janela(meses: int) -> tuple[date, date]:
    hoje = datetime.now(TZ).date()
    ini = hoje.replace(day=1)
    for _ in range(meses - 1):
        ini = (ini - timedelta(days=1)).replace(day=1)
    fim = (hoje.replace(day=1) + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return ini, fim


def buscar(api: Acessorias, ini: date, fim: date) -> dict:
    empresas = api.empresas(ativa="S")
    print(f"{len(empresas)} empresas ativas; buscando entregas de {ini} a {fim}...", flush=True)
    linhas, status_vistos = [], {}
    for i, emp in enumerate(empresas, 1):
        cnpj = so_digitos(emp.get("Identificador", ""))
        if not cnpj:
            continue
        try:
            paginas = api.paginar(f"deliveries/{cnpj}/", {
                "DtInitial": ini.isoformat(), "DtFinal": fim.isoformat(), "config": True})
        except ErroAcessorias as e:
            print(f"  aviso {cnpj}: {e}", file=sys.stderr)
            continue
        for pag in paginas:
            for ent in pag.get("Entregas") or []:
                cfg = ent.get("Config") or {}
                st = ent.get("Status", "")
                status_vistos[st] = status_vistos.get(st, 0) + 1
                dt_ent = ent.get("EntDtEntrega") or ""
                linhas.append([
                    ent.get("EntDtPrazo") or "",                    # 0 prazo
                    "" if dt_ent.startswith("0000") else dt_ent,    # 1 data entrega
                    classificar(st),                                # 2 categoria
                    st,                                             # 3 status original
                    cfg.get("DptoNome") or "Sem departamento",      # 4 depto
                    cfg.get("RespPrazo") or ent.get("RespEntrega") or "Sem responsável",  # 5 resp
                    ent.get("Nome") or "",                          # 6 obrigação
                    emp.get("Razao") or "",                         # 7 empresa
                ])
        if i % 25 == 0:
            print(f"  {i}/{len(empresas)} empresas, {len(linhas)} entregas", flush=True)
    return {
        "gerado_em": datetime.now(TZ).strftime("%d/%m/%Y %H:%M"),
        "inicio": ini.isoformat(), "fim": fim.isoformat(),
        "status": status_vistos,
        "colunas": ["prazo", "entrega", "cat", "status", "dpto", "resp", "obrigacao", "empresa"],
        "entregas": linhas,
    }


def gerar_html(dados: dict) -> Path:
    modelo = MODELO.read_text(encoding="utf-8")
    payload = json.dumps(dados, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    HTML.parent.mkdir(parents=True, exist_ok=True)
    HTML.write_text(modelo.replace("/*__DADOS__*/null", payload), encoding="utf-8")
    return HTML


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--cache", action="store_true", help="não chama a API; usa o último download")
    p.add_argument("--meses", type=int, default=2, help="meses de histórico (padrão 2)")
    a = p.parse_args(argv)

    if a.cache:
        dados = json.loads(CACHE.read_text(encoding="utf-8"))
    else:
        ini, fim = janela(a.meses)
        dados = buscar(Acessorias(carregar_token()), ini, fim)
        SAIDA.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
        print("Status encontrados:", json.dumps(dados["status"], ensure_ascii=False))
    print(f"Dashboard: {gerar_html(dados)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
