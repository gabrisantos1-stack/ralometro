#!/usr/bin/env python3
"""Robô do Ralômetro: baixa dados oficiais e gera dados/politicos.json.
Só usa a biblioteca padrão do Python. Rodar:  python3 robo/atualizar.py
Se uma fonte falhar, o grupo dela mantém os dados da última coleta boa."""
import csv, io, json, re, socket, sys, time, zipfile, unicodedata, tempfile, datetime as dt, html
import urllib.request, urllib.parse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
SAIDA = RAIZ / "dados" / "politicos.json"
CONF = json.loads((RAIZ / "robo" / "config.json").read_text("utf-8"))
SALARIO = CONF["salario_mensal"]          # teto: deputado, senador, ministro, presidente, vice
SAL_ANO = round(SALARIO * 13, 2)          # 12 meses + 13º
HOJE = dt.date.today()

PRAZO = [float("inf")]      # hora limite do grupo atual: fonte lenta não pode segurar o robô
LIMITE = 12 * 60
HOSTS = {}                  # servidor -> respondeu?
def alcanca(host):
    """Testa uma vez se o servidor aceita conexão. Alguns sites do governo recusam os computadores do GitHub."""
    if urllib.request.getproxies().get("https"): return True
    if host not in HOSTS:
        for i in range(3):
            try: socket.create_connection((host, 443), 12).close(); HOSTS[host] = True; break
            except OSError as e: HOSTS[host] = False; time.sleep(2)
        print(f"  {host}: {'respondeu' if HOSTS[host] else 'NÃO respondeu'}")
    return HOSTS[host]
def baixa(url, tent=4, espera=90):
    h = urllib.parse.urlsplit(url).hostname
    if not alcanca(h): raise RuntimeError(f"{h} não aceita conexão daqui")
    for i in range(tent):
        if time.time() > PRAZO[0]: raise RuntimeError("passou do tempo limite do grupo")
        try:
            r = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Ralometro; dados abertos)"})
            with urllib.request.urlopen(r, timeout=espera) as f: return f.read()
        except Exception as e:
            if i == tent - 1: raise
            time.sleep(2 * (i + 1))
def bj(url): return json.loads(baixa(url))
def norm(s): return re.sub(r"\s+", " ", unicodedata.normalize("NFD", s or "").encode("ascii", "ignore").decode().upper()).strip()
def br(s):
    s = (s or "").strip().replace("R$", "").strip()
    return float(s.replace(".", "").replace(",", ".")) if s else 0.0
def meses_atras(ano, mes, n):
    """lista (ano,mes) dos n meses terminando em (ano,mes)"""
    k = ano * 12 + mes - 1
    return [((k - i) // 12, (k - i) % 12 + 1) for i in range(n)][::-1]
def nome_mes(am): return ["jan","fev","mar","abr","mai","jun","jul","ago","set","out","nov","dez"][am[1]-1] + "/" + str(am[0])
def fecha(p, itens):
    p["itens"] = [[k, round(v)] for k, v in itens if v and v > 0]
    p["total"] = sum(v for _, v in p["itens"]); return p

# ---------------------------------------------------------------- CÂMARA
def camara():
    lista = bj("https://dadosabertos.camara.leg.br/api/v2/deputados?itens=600&ordem=ASC&ordenarPor=nome")["dados"]
    # até setembro a janela de 12 meses pode começar dois anos atrás
    anos = (HOJE.year - 2, HOJE.year - 1, HOJE.year) if HOJE.month <= 9 else (HOJE.year - 1, HOJE.year)
    parou = []
    def pagina(d):
        if parou: raise RuntimeError("câmara: " + parou[0])
        try: return pagina_(d)
        except Exception as e: parou.append(repr(e)); raise
    def pagina_(d):
        verba = {}
        for a in anos:
            try: t = baixa(f"https://www.camara.leg.br/deputados/{d['id']}/verba-gabinete?ano={a}", tent=2 if a == HOJE.year and HOJE.month <= 3 else 5).decode("utf-8", "ignore")
            except Exception:
                if a == HOJE.year and HOJE.month <= 3: continue   # começo do ano: a página do ano novo ainda não existe
                raise
            tab = re.search(r"<table.*?</table>", t, re.S)
            for m, _, g in re.findall(r"<td>\s*(\d\d)\s*</td>\s*<td[^>]*>\s*([\d.,]+)\s*</td>\s*<td[^>]*>\s*([\d.,]+)\s*</td>", tab.group(0) if tab else ""):
                verba[(a, int(m))] = br(g)
        t = baixa(f"https://www.camara.leg.br/deputados/{d['id']}?ano={HOJE.year if HOJE.month >= 11 else HOJE.year - 1}").decode("utf-8", "ignore")
        t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))
        m = re.search(r"Pessoal de gabinete \? (\d+) pessoas(?: neste ano, sendo (\d+) ativas)?", t)
        aux = re.search(r"Auxílio-moradia \? (.{0,60})", t)
        return d["id"], verba, (int(m.group(2) or m.group(1)) if m else None), (aux.group(1) if aux else "")
    with ThreadPoolExecutor(8) as ex: pag = {i: (v, q, a) for i, v, q, a in ex.map(pagina, lista)}
    # último mês que a Câmara já publicou para a maioria
    cont = defaultdict(int)
    for v, _, _ in pag.values():
        for k in v: cont[k] += 1
    fim = max(k for k, c in cont.items() if c > max(cont.values()) * .6)
    jan = meses_atras(*fim, 12); sj = set(jan)
    cota = defaultdict(lambda: defaultdict(float))
    for a in sorted({x[0] for x in jan}):
        z = zipfile.ZipFile(io.BytesIO(baixa(f"https://www.camara.leg.br/cotas/Ano-{a}.csv.zip", espera=300)))
        for r in csv.DictReader(io.TextIOWrapper(z.open(z.namelist()[0]), "utf-8-sig"), delimiter=";"):
            if r["ideCadastro"] and (int(r["numAno"]), int(r["numMes"])) in sj:
                # o arquivo traz o líquido com sinal trocado em quase tudo, menos passagens.
                # vale o tamanho do líquido com o sinal do DOCUMENTO (negativo = bilhete devolvido)
                liq, doc = abs(float(r["vlrLiquido"] or 0)), float(r["vlrDocumento"] or 0)
                cota[int(float(r["ideCadastro"]))][(int(r["numAno"]), int(r["numMes"]))] += liq if doc >= 0 else -liq
    # auditoria: compara 12 deputados com o total que a própria Câmara mostra na página deles
    M = dict(zip("JAN FEV MAR ABR MAI JUN JUL AGO SET OUT NOV DEZ".split(), range(1, 13))); erro = 0
    antigos = [d for d in lista if sum(k in pag[d["id"]][0] for k in jan) == 12]
    for d in antigos[:: max(1, len(antigos) // 12)][:12]:
        of = 0
        for a in sorted({x[0] for x in jan}):
            t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", baixa(f"https://www.camara.leg.br/deputados/{d['id']}?ano={a}").decode("utf-8", "ignore"))))
            i = t.find("Cota parlamentar ?"); f = t.find("Verba de gabinete ?", i)
            of += sum(br(x) for m, x in re.findall(r"\b([A-Z]{3}) (-?[\d.]+,\d\d)", t[i:f]) if (a, M.get(m)) in sj)
        if abs(of - sum(cota[d["id"]].values())) > max(500, of * .02): erro += 1; print("  divergência:", d["nome"], round(of), round(sum(cota[d["id"]].values())))
    print(f"  auditoria da cota: {12 - erro} de 12 batem com a página oficial")
    if erro > 2: raise RuntimeError("cota não bate com a página oficial")
    out = []
    for d in lista:
        v, q, aux = pag[d["id"]]
        ms = [k for k in jan if v.get(k, 0) > 1000]; n = len(ms); f = 12 / n if n else 0
        p = dict(id=f"d{d['id']}", n=d["nome"], c="dep", p=d["siglaPartido"], uf=d["siglaUf"], u=f"https://www.camara.leg.br/deputados/{d['id']}")
        if q: p["eq"] = q
        if n < 3: p["sem"] = 1; fecha(p, [("salario", SAL_ANO)])
        else:
            if n < 12: p["proj"] = n
            z = re.match(r"\s*Rece\w+ .{0,12}?R\$ ([\d.]+(?:,\d\d)?)", aux); mor = br(z.group(1)) if z else 0
            fecha(p, [("salario", SAL_ANO), ("gabinete", sum(v[k] for k in ms) * f), ("cota", sum(cota[d["id"]][k] for k in ms) * f)   # só os meses em que estava no cargo
                       , ("moradia", mor)])
        out.append(p)
    return out, f"{nome_mes(jan[0])} a {nome_mes(jan[-1])}"

# ---------------------------------------------------------------- SENADO
def senado():
    B = "https://adm.senado.gov.br/adm-dadosabertos/api/v1"
    ref = HOJE.year if HOJE.month == 12 else HOJE.year - 1
    L = bj("https://legis.senado.leg.br/dadosabertos/senador/lista/atual.json")["ListaParlamentarEmExercicio"]["Parlamentares"]["Parlamentar"]
    ativos = bj(f"{B}/servidores/servidores/ativos")
    # folha normal do mês fechado mais recente que não seja nov/dez/jun (13º)
    k = HOJE.year * 12 + HOJE.month - 2; rem = None
    for _ in range(8):
        a, m = k // 12, k % 12 + 1; k -= 1
        if m in (6, 11, 12): continue
        try: rem = bj(f"{B}/servidores/remuneracoes/{a}/{m}")
        except Exception: rem = None
        if rem and len(rem) > 3000: break
    # atenção: o "sequencial" NÃO é o mesmo nas duas bases; casar pelo nome completo
    bruto = defaultdict(lambda: defaultdict(float))
    for r in rem:
        if r["tipo_folha"] != "Normal": continue
        bruto[norm(r["nome"])][r["sequencial"]] += sum(br(r[c]) for c in ("remuneracao_basica","vantagens_pessoais","funcao_comissionada","horas_extras","abono_permanencia","reversao_teto_constitucional","auxilios","vantagens_indenizatorias"))
    porlot = defaultdict(list)
    for s in ativos:
        if s.get("vinculo") == "PARLAMENTAR": continue        # o próprio senador; salário entra à parte
        x = norm((s.get("lotacao") or {}).get("nome"))
        z = re.search(r"\bSENADORA?\s+(.+)$", x)
        if z and ("GABINETE DO SENADOR" in x or "GABINETE DA SENADORA" in x or "ESCRITORIO" in x): porlot[z.group(1)].append(norm(s["nome"]))
    out, usados = [], set()
    def um(P):
        I = P["IdentificacaoParlamentar"]; cod = I["CodigoParlamentar"]
        return P, bj(f"{B}/senadores/{cod}/recursos-utilizados?ano={ref}")["data"][0]
    with ThreadPoolExecutor(6) as ex: dados = list(ex.map(um, L))
    for P, R in dados:
        I = P["IdentificacaoParlamentar"]; nm = norm(I["NomeParlamentar"])
        ex_ = (P["Mandato"].get("Exercicios") or {}).get("Exercicio") or []
        if isinstance(ex_, dict): ex_ = [ex_]
        ini = max([e["DataInicio"] for e in ex_ if not e.get("DataFim")] or ["1900-01-01"])
        fim = dt.date(ref, 12, 31) if ref < HOJE.year else HOJE
        ini_d = max(dt.date.fromisoformat(ini), dt.date(ref, 1, 1)); dias = (fim - ini_d).days + 1
        ch = nm if nm in porlot else next((x for x in porlot if x.startswith(nm + " ") or nm.startswith(x + " ")), nm)
        seqs = porlot.get(ch, []); usados.add(ch)
        p = dict(id=f"s{I['CodigoParlamentar']}", n=I["NomeParlamentar"], c="sen", p=I.get("SiglaPartidoParlamentar") or "", uf=I.get("UfParlamentar") or P["Mandato"]["UfParlamentar"],
                 u=f"https://www25.senado.leg.br/web/senadores/senador/-/perfil/{I['CodigoParlamentar']}")
        if seqs: p["eq"] = len(seqs)
        # quem voltou ao cargo no meio do ano tem gasto anterior no mesmo ano: não projeta, usa o valor real
        cota = R["cotas"]["totalValor"] or 0; out_ = R["gastosNaoInclusos"]["totalValor"] or 0
        f = 1
        if dias < 330:
            antes = [e for e in ex_ if e.get("DataFim") and e["DataFim"] >= f"{ref}-01-01"]
            if dias <= 0 and cota > 0: pass                    # reeleito: o mandato é novo, mas o gasto do ano é dele
            elif not antes: f = 365 / max(dias, 1); p["proj"] = max(1, round(dias / 30.4))
        if dias < 60 and f > 1: p["sem"] = 1; fecha(p, [("salario", SAL_ANO)])
        else: fecha(p, [("salario", SAL_ANO), ("gabinete", sum(min(bruto[s].values()) for s in seqs if s in bruto) * 12), ("cota", cota * f), ("outros", out_ * f)])
        if not seqs: print("  aviso: sem equipe casada:", nm)
        out.append(p)
    print("  lotações sem senador:", [x for x in porlot if x not in usados])
    return out, f"cota de {ref}; equipe pela folha de {nome_mes((a, m))} × 12"

# ---------------------------------------------------------------- MINISTROS (viagens pagas)
def ministros():
    L = CONF["ministros"]; alvo = {norm(x["oficial"]): x for x in L}
    fimd = HOJE.replace(day=1) - dt.timedelta(days=1); jan = meses_atras(fimd.year, fimd.month, 12); sj = set(jan)
    soma, qt, novos = defaultdict(float), defaultdict(int), set()
    for a in sorted({x[0] for x in jan}):
        with tempfile.TemporaryFile() as tmp:
            r = urllib.request.Request(f"https://portaldatransparencia.gov.br/download-de-dados/viagens/{a}", headers={"User-Agent": "Mozilla/5.0 (Ralometro)"})
            with urllib.request.urlopen(r, timeout=600) as f:
                while (b := f.read(1 << 20)): tmp.write(b)
            z = zipfile.ZipFile(tmp); arq = next(n for n in z.namelist() if n.endswith("_Viagem.csv"))
            for r in csv.DictReader(io.TextIOWrapper(z.open(arq), "latin1"), delimiter=";"):
                if r["Função"] != "CNE-0001": continue
                k = norm(r["Nome"])
                d = r["Período - Data de início"].split("/")
                if k not in alvo and (int(d[2]), int(d[1])) >= jan[-1]: novos.add(f"{r['Nome']} ({r['Nome do órgão superior']})")
                if k not in alvo or r["Situação"] != "Realizada": continue
                if (int(d[2]), int(d[1])) in sj:
                    soma[k] += br(r["Valor diárias"]) + br(r["Valor passagens"]) + br(r["Valor outros gastos"]) - br(r["Valor devolução"]); qt[k] += 1
    if novos: print("  AVISO, ministro fora do config.json:", sorted(novos))
    out = []
    for k, x in alvo.items():
        p = dict(id="m" + re.sub(r"\W", "", k.title())[:24], n=x["nome"], c="min", p=x.get("partido", ""), uf="", cargo=x["cargo"], parcial=1, u="https://portaldatransparencia.gov.br/viagens", vg=qt[k])
        ini = tuple(map(int, x["posse"].split("-")[:2])); n = min(12, sum(1 for j in jan if j >= ini))
        if n < 2: p["sem"] = 1; fecha(p, [("salario", SAL_ANO)])
        else:
            if n < 12: p["proj"] = n
            fecha(p, [("salario", SAL_ANO), ("viagens", soma[k] * 12 / n)])
        out.append(p)
    return out, f"viagens de {nome_mes(jan[0])} a {nome_mes(jan[-1])}"

# ---------------------------------------------------------------- STF
def stf():
    k = HOJE.year * 12 + HOJE.month - 2; folhas = {}
    # últimos 9 meses "normais" (sem jun/nov/dez, que carregam 13º)
    for _ in range(24):
        if len(folhas) == 9: break
        a, m = k // 12, k % 12 + 1; k -= 1
        if m in (6, 11, 12): continue
        q = urllib.parse.urlencode({"utf8": "✓", "tipo_relatorio": "CSV", "q[ano_eq]": a, "q[mes_eq]": m, "q[id_aux_eq]": 0})
        t = baixa("https://egesp-portal.stf.jus.br/transparencia/rendimento_folha?" + q, espera=200).decode("utf-8-sig", "ignore")
        if t.lstrip().startswith("<") or t.count("\n") < 500: continue      # mês ainda não publicado
        vistos = set(); folhas[(a, m)] = []
        for l in list(csv.reader(io.StringIO(t)))[1:]:          # a base às vezes repete a mesma linha
            if tuple(l) not in vistos: vistos.add(tuple(l)); folhas[(a, m)].append(l)
    if len(folhas) < 6: raise RuntimeError("STF: poucas folhas publicadas")
    out = []
    for x in CONF["stf"]:
        g = norm(x["gabinete"]); tot = n = 0; eq = 0; sal = []
        for am in sorted(folhas):
            ls = [r for r in folhas[am] if norm(r[5]) == g and norm(r[2]) != "MINISTRO"]
            sal += [float(r[7] or 0) for r in folhas[am] if norm(r[2]) == "MINISTRO" and norm(r[1]) == norm(x["oficial"])]
            if ls: tot += sum(float(r[7] or 0) for r in ls); n += 1; eq = len(ls)
        if not n: raise RuntimeError("STF: gabinete não encontrado " + g)
        p = dict(id="j" + re.sub(r"\W", "", norm(x["nome"]).title()), n=x["nome"], c="stf", p="", uf="", cargo="Ministro do STF" if x.get("g") != "f" else "Ministra do STF", eq=eq, u="https://egesp-portal.stf.jus.br/transparencia/rendimento_folha")
        if x.get("presidente"): p["pres"] = 1
        if not sal: raise RuntimeError("STF: contracheque não encontrado " + x["oficial"])
        sal = sorted(sal[-3:]); med = sal[len(sal) // 2]          # mediana dos 3 últimos: ignora férias e atrasados
        out.append(fecha(p, [("salario", med * 13), ("gabinete", tot / n * 12)]))
    ams = sorted(folhas); return out, f"média da folha de {nome_mes(ams[0])} a {nome_mes(ams[-1])}, sem 13º"

def presidencia():
    return [fecha(dict(id="p" + str(i), n=x["nome"], c="pre", p=x["partido"], uf="", cargo=x["cargo"], parcial=1, so_salario=1, u=x["fonte"]), [("salario", SAL_ANO)]) for i, x in enumerate(CONF["presidencia"])], "salário em vigor"

# homônimo no Senado: vale o MENOR contracheque, para nunca inflar
def main():
    velho = json.loads(SAIDA.read_text("utf-8")) if SAIDA.exists() else {"grupos": {}, "politicos": []}
    grupos, todos, falhas = {}, [], []
    MIN = {"dep": 480, "sen": 75, "min": 20, "stf": 9, "pre": 2}
    so = sys.argv[1:]
    for cod, fn in (("pre", presidencia), ("stf", stf), ("sen", senado), ("min", ministros), ("dep", camara)):
        t0 = time.time(); PRAZO[0] = t0 + LIMITE
        try:
            if so and cod not in so: raise RuntimeError("pulado")
            ps, per = fn()
            if len(ps) < MIN[cod]: raise RuntimeError(f"só {len(ps)} nomes")
            com = [p["total"] for p in ps if not p.get("sem")]
            grupos[cod] = dict(periodo=per, media=round(sum(com) / len(com)) if com else 0, qtd=len(ps), em=HOJE.isoformat())
            # recém-chegado sem dado: usa a média do grupo, marcado
            ant = [p for p in velho["politicos"] if p["c"] == cod]
            mv = grupos[cod]["media"] or velho["grupos"].get(cod, {}).get("media", 0)
            for p in ps:
                if p.get("sem"): p["total"] = mv
            todos += ps; print(f"{cod}: {len(ps)} ok, média {grupos[cod]['media']:,} ({time.time()-t0:.0f}s) {per}")
        except Exception as e:
            falhas.append(cod); print(f"{cod}: FALHOU ({e!r}); mantendo a coleta anterior", file=sys.stderr)
            if cod in velho["grupos"]:
                grupos[cod] = velho["grupos"][cod]; todos += [p for p in velho["politicos"] if p["c"] == cod]
    J = dict(atualizado=min(g["em"] for g in grupos.values()), minimo=CONF["salario_minimo"], salario=SALARIO, grupos=grupos, politicos=todos)
    SAIDA.write_text(json.dumps(J, ensure_ascii=False, separators=(",", ":")), "utf-8")
    print("gravado:", len(todos), "nomes; falhas:", falhas or "nenhuma")
    if len(falhas) >= 3: sys.exit(1)
if __name__ == "__main__":
    sys.stdout.reconfigure(line_buffering=True)
    main()
