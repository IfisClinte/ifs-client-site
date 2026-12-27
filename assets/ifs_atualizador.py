#!/usr/bin/env python3
"""
Atualizador local do IFS Client (Termux/PC). Abre uma pagina em http://localhost:8080 onde voce escolhe o arquivo novo:
  - um .jar do IFS            -> enviado ao servidor que o MOD abre dentro do jogo (aba Rede > Atualizador)
  - um .zip do codigo-fonte   -> descompactado em ~/IFSClient, compilado (build.sh) e o jar enviado ao mod
O mod guarda o arquivo e voce toca em "Aplicar" no menu do mod quando quiser; depois reinicie o jogo.
Sem o codigo do mod (campo vazio) ele instala direto na pasta mods, como antes.

Uso:   python ~/IFSClient/tools/ifs_atualizador.py            (depois abra o link que aparecer)
       python ifs_atualizador.py --mods /caminho/da/pasta/mods --porta 8080

Seguranca: so escuta em 127.0.0.1 (nao aparece para outros aparelhos) e exige um codigo aleatorio no link.
Somente biblioteca padrao do Python.
"""
import argparse, html, io, json, os, secrets, shutil, subprocess, sys, threading, time, zipfile, urllib.request, urllib.error
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(HERE, "ifs_atualizador.json")
DEFAULT_MODS = "/storage/emulated/0/Android/data/git.artdeell.mjlaunch/files/instances/fabric-loader-0.20.1-1.21.11-a939c966-c1eb-4f92-b244-08d94e2be210/mods"
PROJECT = os.path.expanduser("~/IFSClient")
DOWNLOAD = "/sdcard/Download"
MAX = 300 * 1024 * 1024

state = {"log": [], "busy": False, "done": False}
TOKEN = secrets.token_urlsafe(9)


def load_conf():
    try:
        with open(CONF) as f:
            return json.load(f)
    except Exception:
        return {}


def save_conf(c):
    try:
        with open(CONF, "w") as f:
            json.dump(c, f)
    except Exception:
        pass


def log(msg):
    state["log"].append(time.strftime("%H:%M:%S ") + msg)
    print(msg, flush=True)


def ifs_id(path):
    """True se o jar tem fabric.mod.json com id ifs."""
    try:
        with zipfile.ZipFile(path) as z:
            return json.loads(z.read("fabric.mod.json")).get("id") in ("ifs", "anubis")
    except Exception:
        return False


def install_jar(jar, mods):
    if not ifs_id(jar):
        log("ERRO: esse .jar nao e o IFS Client (fabric.mod.json sem id 'ifs').")
        return False
    if os.path.basename(jar).endswith("-sources.jar") or os.path.basename(jar).endswith("-dev.jar"):
        log("ERRO: use o jar normal, nao o -sources/-dev.")
        return False
    name = os.path.basename(jar)
    try:
        os.makedirs(mods, exist_ok=True)
        removed = 0
        for f in os.listdir(mods):
            p = os.path.join(mods, f)
            if f.lower().endswith(".jar") and p != os.path.join(mods, name) and ifs_id(p):
                os.remove(p); removed += 1
        shutil.copyfile(jar, os.path.join(mods, name))
        log("OK: %s instalado em %s (%d jar(s) antigo(s) removido(s))." % (name, mods, removed))
    except Exception as e:
        log("ERRO ao copiar para a pasta mods: %s" % e)
        log("Se for permissao do Android, copie pelo gerenciador de arquivos: " + os.path.join(DOWNLOAD, name))
    try:
        if os.path.isdir(DOWNLOAD):
            shutil.copyfile(jar, os.path.join(DOWNLOAD, name))
            log("Copia tambem em Download/%s" % name)
    except Exception:
        pass
    return True


def find_mod(host="127.0.0.1"):
    """Procura o servidor do mod (portas 8770-8779). Devolve a porta ou None."""
    for p in range(8770, 8780):
        try:
            with urllib.request.urlopen("http://%s:%d/ping" % (host, p), timeout=0.6) as r:
                if r.read(64).startswith(b"IFS-UPDATE"):
                    return p
        except Exception:
            pass
    return None


def send_to_mod(jar, target):
    host, token = target["host"], target["token"]
    port = find_mod(host)
    if not port:
        log("ERRO: nao achei o servidor do mod em %s. Abra o jogo e ligue 'Receber atualizacao' no Hub (aba Rede)." % host)
        return False
    name = os.path.basename(jar)
    if not ifs_id(jar):
        log("ERRO: esse .jar nao e o IFS Client (fabric.mod.json sem id 'ifs').")
        return False
    with open(jar, "rb") as f:
        body = f.read()
    req = urllib.request.Request("http://%s:%d/jar" % (host, port), data=body, method="POST",
                                 headers={"X-Token": token, "X-Name": name, "Content-Type": "application/octet-stream"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            log("ENVIADO ao mod (%s:%d): %s. Agora toque em 'Aplicar agora' no Hub > Rede e reinicie o jogo." % (host, port, r.read().decode()))
        return True
    except urllib.error.HTTPError as e:
        log("ERRO do mod: %s %s" % (e.code, e.read().decode("utf-8", "ignore")))
    except Exception as e:
        log("ERRO ao enviar: %s" % e)
    return False


SIGN_KEY = os.path.expanduser("~/ifs_sign_key.txt")


def sh(cmd, timeout=300):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def jar_version(jar):
    try:
        with zipfile.ZipFile(jar) as z:
            return json.loads(z.read("fabric.mod.json")).get("version", "")
    except Exception:
        return ""


def publish_github(jar, repo):
    """Assina o jar e cria a release no GitHub (cria o repositorio se nao existir). Os clientes veem a release e avisam."""
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+", repo or ""):
        log("GitHub: informe o repositorio no formato dono/nome (ex.: joao/ifs-client).")
        return False
    if not shutil.which("gh"):
        log("GitHub: o programa 'gh' nao esta instalado. No Termux: pkg install gh")
        return False
    rc, out = sh(["gh", "auth", "status"])
    if rc != 0:
        log("GitHub: voce nao esta logado. No Termux rode: gh auth login   (escolha GitHub.com > HTTPS > Login with a web browser)")
        return False
    if not os.path.exists(SIGN_KEY):
        log("GitHub: falta a chave de assinatura (%s). Faca a configuracao inicial (comando 'GitHub' do tutorial) antes de publicar." % SIGN_KEY)
        return False
    ver = jar_version(jar)
    if not ver:
        log("GitHub: nao consegui ler a versao do jar.")
        return False
    rc, out = sh(["gh", "repo", "view", repo])
    if rc != 0:
        log("GitHub: repositorio %s nao existe. Criando (publico)..." % repo)
        rc, out = sh(["gh", "repo", "create", repo, "--public", "--description", "IFS Client - releases"])
        if rc != 0:
            log("GitHub: nao consegui criar o repositorio: %s" % out[-300:])
            return False
    rc, out = sh(["java", "-cp", jar, "com.ifs.client.p2p.SignTool", "sign", jar, SIGN_KEY])
    if rc != 0 or not os.path.exists(jar + ".sig"):
        log("GitHub: falhou ao assinar: %s" % out[-300:])
        return False
    rc, _ = sh(["gh", "release", "view", ver, "--repo", repo])
    if rc == 0:
        log("GitHub: a versao %s ja foi publicada. Aumente mod_version no gradle.properties e compile de novo." % ver)
        return False
    rc, out = sh(["gh", "release", "create", ver, jar, jar + ".sig", "--repo", repo, "--title", "IFS " + ver,
                  "--notes", "Atualizacao automatica do IFS Client " + ver], timeout=600)
    if rc != 0:
        log("GitHub: falhou ao publicar: %s" % out[-300:])
        return False
    log("PUBLICADO no GitHub: %s versao %s. Os clientes avisam e atualizam em ate 30 min." % (repo, ver))
    return True


def prepare_signing(project, repo):
    """Antes de compilar: garante a chave de assinatura (cria na 1a vez) e grava chave publica + repositorio nos recursos do mod."""
    tool = os.path.join(project, "src", "main", "java", "com", "ifs", "client", "p2p", "SignTool.java")
    if not os.path.exists(SIGN_KEY) or not os.path.exists(SIGN_KEY + ".pub"):
        rc, out = sh(["java", tool, "keygen", SIGN_KEY])
        if rc != 0 or not os.path.exists(SIGN_KEY + ".pub"):
            log("GitHub: nao consegui criar a chave de assinatura: %s" % out[-300:])
            return False
        log("GitHub: chave de assinatura criada em %s. GUARDE esse arquivo (sem ele nao da para publicar versoes novas)." % SIGN_KEY)
    res = os.path.join(project, "src", "main", "resources")
    with open(SIGN_KEY + ".pub") as f:
        pub = f.read().strip()
    with open(os.path.join(res, "ifs-update-pubkey.txt"), "w") as f:
        f.write(pub + "\n")
    with open(os.path.join(res, "ifs-update.txt"), "w") as f:
        f.write("repo=%s\n" % repo)
    return True


def deliver(jar, target):
    conf = load_conf()
    ok = True
    if target.get("token"):
        ok = send_to_mod(jar, target)
        try:
            if ok and os.path.isdir(DOWNLOAD):
                shutil.copyfile(jar, os.path.join(DOWNLOAD, os.path.basename(jar)))
        except Exception:
            pass
    elif target.get("mods"):
        ok = install_jar(jar, target["mods"])
    if conf.get("publicar") and conf.get("repo"):
        try:
            publish_github(jar, conf["repo"])
        except Exception as e:
            log("GitHub: erro %s" % e)
    if conf.get("pubworker"):
        try:
            sig_path = ensure_signed(jar)
            v, size = publish_update_to_worker(jar, sig_path, conf)
            log("SERVIDOR CENTRAL: versao %s publicada e CONFERIDA no ar (%d bytes)." % (v, size))
        except Exception as e:
            log("SERVIDOR CENTRAL: falhou ao publicar: %s" % e)
            return ok
        try:
            path = publish_site_update(jar, v, "Publicado automaticamente pelo atualizador.", conf)
            log("SITE IFS CLIENT: %s atualizado e enviado (git push CONFERIDO)." % os.path.basename(path))
        except Exception as e:
            log("SITE IFS CLIENT: falhou ao atualizar/publicar: %s" % e)
    return ok


def work_jar(data, filename, target):
    import tempfile
    try:
        d = tempfile.mkdtemp(prefix="ifs_")
        tmp = os.path.join(d, os.path.basename(filename))
        with open(tmp, "wb") as f:
            f.write(data)
        try:
            deliver(tmp, target)
        finally:
            shutil.rmtree(d, ignore_errors=True)
    except Exception as e:
        log("ERRO: %s" % e)
    finally:
        state["busy"] = False; state["done"] = True


def work_zip(data, filename, target):
    try:
        log("Recebi o codigo-fonte (%s). Descompactando em %s ..." % (filename, PROJECT))
        tmpdir = PROJECT + ".novo"
        shutil.rmtree(tmpdir, ignore_errors=True)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            z.extractall(tmpdir)
        inner = os.path.join(tmpdir, "IFSClient")
        src = inner if os.path.isdir(inner) else tmpdir
        if not os.path.exists(os.path.join(src, "build.gradle")):
            log("ERRO: o zip nao parece ser o codigo do IFS (sem build.gradle).")
            return
        shutil.rmtree(PROJECT, ignore_errors=True)
        shutil.move(src, PROJECT)
        shutil.rmtree(tmpdir, ignore_errors=True)
        conf0 = load_conf()
        if conf0.get("publicar") and conf0.get("repo"):
            if not prepare_signing(PROJECT, conf0["repo"]):
                return
            log("GitHub: chave publica e repositorio gravados no mod.")
        log("Compilando (isso leva alguns minutos)...")
        os.chmod(os.path.join(PROJECT, "build.sh"), 0o755)
        try: os.chmod(os.path.join(PROJECT, "gradlew"), 0o755)
        except Exception: pass
        p = subprocess.Popen(["bash", "build.sh"], cwd=PROJECT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in p.stdout:
            line = line.rstrip()
            if line:
                state["log"].append(line)
        p.wait()
        libs = os.path.join(PROJECT, "build", "libs")
        jars = [f for f in os.listdir(libs) if f.endswith(".jar") and "sources" not in f and "dev" not in f] if os.path.isdir(libs) else []
        if p.returncode != 0 or not jars:
            log("ERRO: a compilacao falhou. Veja as linhas acima e me mande.")
            return
        deliver(os.path.join(libs, sorted(jars)[-1]), target)
    except Exception as e:
        log("ERRO: %s" % e)
    finally:
        state["busy"] = False; state["done"] = True


# ------------------------------------------------------------------ proxy (SOCKS5)
import socket, re


def publish_proxies_to_worker(conf):
    """Envia conf["proxies"] (os que estao funcionando) para o servidor do IFS, para TODO mundo que usa o mod ver na aba Proxy."""
    url = (conf.get("worker") or "").strip().rstrip("/")
    token = (conf.get("admin_token") or "").strip()
    if not url.startswith("https://"):
        raise ValueError("Cole a URL do servidor do IFS (https://...) antes de publicar.")
    if not token:
        raise ValueError("Falta o token de administrador (o mesmo que voce colocou com 'wrangler secret put ADMIN_TOKEN').")
    body = "\n".join("%s\t%s\t%s" % (p["addr"], p.get("cc", ""), p.get("risco", "")) for p in conf.get("proxies", []) if p.get("ok"))
    req = urllib.request.Request(url + "/admin/proxies", data=body.encode("utf-8"), method="POST",
                                  headers={"X-Admin": token, "X-Client": "ifs", "Content-Type": "text/plain"})
    with urllib.request.urlopen(req, timeout=15) as r:
        if r.status != 200:
            raise RuntimeError("servidor respondeu %s" % r.status)
    return body.count("\n") + (1 if body else 0)


def ensure_signed(jar):
    """Garante que existe jar+'.sig', assinando agora se preciso (mesma chave usada pro GitHub)."""
    sig_path = jar + ".sig"
    if os.path.exists(sig_path):
        return sig_path
    if not os.path.exists(SIGN_KEY):
        raise ValueError("Falta a chave de assinatura (%s). Publique uma vez no GitHub (cria a chave sozinha) ou rode o SignTool manualmente." % SIGN_KEY)
    rc, out = sh(["java", "-cp", jar, "com.ifs.client.p2p.SignTool", "sign", jar, SIGN_KEY])
    if rc != 0 or not os.path.exists(sig_path):
        raise RuntimeError("falhou ao assinar: %s" % out[-300:])
    return sig_path


def publish_update_to_worker(jar, sig_path, conf):
    """Manda o .jar assinado pro servidor central (worker): e ele que os clientes do mod vao consultar pra atualizar sozinhos.
    CONFERE depois (GET /update) que a versao realmente ficou disponivel antes de dizer que deu certo."""
    url = (conf.get("worker") or "").strip().rstrip("/")
    token = (conf.get("admin_token") or "").strip()
    if not url.startswith("https://"):
        raise ValueError("Cole a URL do servidor central (https://...) antes de publicar.")
    if not token:
        raise ValueError("Falta o token de administrador.")
    if not os.path.exists(sig_path):
        raise ValueError("Nao achei %s - assine o jar primeiro (acontece sozinho ao marcar 'publicar no GitHub' ou rode o SignTool manualmente)." % sig_path)
    ver = jar_version(jar)
    if not ver:
        raise ValueError("Nao consegui ler a versao do jar.")
    sig = open(sig_path, "r", encoding="utf-8").read().strip()
    with open(jar, "rb") as f:
        body = f.read()
    req = urllib.request.Request(url + "/admin/update", data=body, method="POST",
                                  headers={"X-Admin": token, "X-Client": "ifs", "X-Version": ver,
                                           "X-Name": os.path.basename(jar), "X-Sig": sig,
                                           "Content-Type": "application/octet-stream"})
    with urllib.request.urlopen(req, timeout=60) as r:
        if r.status != 200:
            raise RuntimeError("servidor central respondeu %s ao publicar" % r.status)
    # confere de verdade que ficou disponivel, em vez de so confiar na resposta 200
    check = urllib.request.Request(url + "/update", headers={"X-Client": "ifs"})
    with urllib.request.urlopen(check, timeout=15) as r:
        got = json.loads(r.read().decode("utf-8", "ignore") or "{}")
    if got.get("version") != ver:
        raise RuntimeError("publiquei mas o servidor central ainda mostra a versao '%s' (esperado '%s') - confira de novo em alguns segundos" % (got.get("version"), ver))
    return ver, got.get("size", 0)


def publish_site_update(jar, ver, notas, conf):
    """Atualiza versions.json no repositorio LOCAL (ja clonado no Termux) do SITE IFS CLIENT e manda (git push).
    Precisa do git ja configurado (usuario/token) no Termux - e o mesmo que voce usou pra subir o site na mao."""
    repo_dir = (conf.get("site_repo") or "").strip()
    if not repo_dir:
        raise ValueError("Informe a pasta local do SITE IFS CLIENT (onde voce deu 'git clone'/'git push' na mao antes).")
    if not os.path.isdir(os.path.join(repo_dir, ".git")):
        raise ValueError("%s nao parece um repositorio git (sem pasta .git)." % repo_dir)
    data_path = os.path.join(repo_dir, "versions.json")
    versions = []
    if os.path.exists(data_path):
        try:
            versions = json.loads(open(data_path, encoding="utf-8").read())
        except Exception:
            versions = []
    versions = [v for v in versions if v.get("version") != ver]
    versions.insert(0, {
        "version": ver,
        "data": time.strftime("%Y-%m-%d"),
        "tamanho": os.path.getsize(jar),
        "notas": notas or "Sem notas desta vez.",
    })
    versions = versions[:50]
    with open(data_path, "w", encoding="utf-8") as f:
        json.dump(versions, f, ensure_ascii=False, indent=1)
    rc, out = sh(["git", "-C", repo_dir, "add", "versions.json"])
    if rc != 0:
        raise RuntimeError("git add falhou: %s" % out[-300:])
    rc, out = sh(["git", "-C", repo_dir, "commit", "-m", "versao %s" % ver])
    if rc != 0 and "nothing to commit" not in out:
        raise RuntimeError("git commit falhou: %s" % out[-300:])
    rc, out = sh(["git", "-C", repo_dir, "push"], timeout=120)
    if rc != 0:
        raise RuntimeError("git push falhou (confira login/token do git no Termux): %s" % out[-400:])
    # confere que o push realmente chegou, comparando o commit local com o do remoto
    rc1, local_head = sh(["git", "-C", repo_dir, "rev-parse", "HEAD"])
    rc2, remote_head = sh(["git", "-C", repo_dir, "rev-parse", "@{u}"])
    if rc1 == 0 and rc2 == 0 and local_head.strip() != remote_head.strip():
        raise RuntimeError("o push nao parece ter chegado no remoto (HEAD local difere do remoto)")
    return data_path


def test_socks5(host, port, timeout=6.0):
    """Testa um proxy SOCKS5 sem login: cumprimento + CONNECT a 1.1.1.1:443. Devolve (ok, ms, mensagem)."""
    t0 = time.time()
    try:
        s = socket.create_connection((host, port), timeout=timeout)
        s.settimeout(timeout)
        s.sendall(b"\x05\x01\x00")
        r = s.recv(2)
        if r != b"\x05\x00":
            s.close()
            return False, 0, "nao e SOCKS5 sem senha (resposta %r)" % r
        s.sendall(b"\x05\x01\x00\x01" + socket.inet_aton("1.1.1.1") + (443).to_bytes(2, "big"))
        r = s.recv(10)
        s.close()
        if len(r) >= 2 and r[0] == 5 and r[1] == 0:
            return True, int((time.time() - t0) * 1000), "funcionando"
        return False, 0, "proxy recusou a conexao (codigo %s)" % (r[1] if len(r) > 1 else "?")
    except Exception as e:
        return False, 0, "falhou: %s" % e


def parse_addr(raw):
    m = re.fullmatch(r"\s*(?:socks5://)?([A-Za-z0-9.\-]{1,100}):([0-9]{2,5})\s*", raw or "")
    if not m or not (1 <= int(m.group(2)) <= 65535):
        return None
    return m.group(1), int(m.group(2))


def targets_all(conf):
    """Aparelhos que recebem o proxy: este (host + codigo) e os 'outros' (uma linha: IP codigo)."""
    out = []
    if conf.get("codigo"):
        out.append({"host": conf.get("host", "127.0.0.1"), "token": conf["codigo"]})
    for ln in (conf.get("outros", "") or "").splitlines():
        parts = ln.split()
        if len(parts) == 2:
            out.append({"host": parts[0], "token": parts[1]})
    return out


def push_proxy(body, conf):
    """Envia a configuracao de proxy ao servidor do mod de cada aparelho. body = 'on|off\\nsocks5\\nhost\\nport'."""
    ts = targets_all(conf)
    if not ts:
        log("ERRO: informe o codigo do mod (acima) para enviar o proxy.")
        return 0
    n = 0
    for t in ts:
        port = find_mod(t["host"])
        if not port:
            log("Nao achei o mod em %s (abra o jogo e ligue o Atualizador)." % t["host"])
            continue
        req = urllib.request.Request("http://%s:%d/proxy" % (t["host"], port), data=body.encode(), method="POST",
                                     headers={"X-Token": t["token"], "Content-Type": "text/plain"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                log("Proxy enviado a %s: %s" % (t["host"], r.read().decode()))
                n += 1
        except urllib.error.HTTPError as e:
            log("%s recusou: %s %s" % (t["host"], e.code, e.read().decode("utf-8", "ignore")))
        except Exception as e:
            log("Erro com %s: %s" % (t["host"], e))
    return n


GEO_URL = "http://ip-api.com/batch?fields=status,country,countryCode,query,proxy,hosting,mobile"


def is_ip(h):
    try:
        socket.inet_aton(h)
        return True
    except Exception:
        return False


def geo_lookup(ips):
    """Consulta ip-api.com (gratis, sem chave) em lotes de 100. Devolve {ip: {pais, cc, risco}}.
    risco: 'limpo' (nem proxy/VPN nem datacenter), 'datacenter', 'vpn/proxy'. E uma ESTIMATIVA: o anti-VPN de cada servidor usa listas proprias."""
    out = {}
    ips = [i for i in dict.fromkeys(ips) if is_ip(i)]
    for k in range(0, len(ips), 100):
        chunk = ips[k:k + 100]
        try:
            req = urllib.request.Request(GEO_URL, data=json.dumps(chunk).encode(), method="POST",
                                         headers={"Content-Type": "application/json", "User-Agent": "IFS-Atualizador"})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.loads(r.read().decode("utf-8", "ignore"))
            for d in data:
                if d.get("status") != "success":
                    continue
                risco = "vpn/proxy" if d.get("proxy") else ("datacenter" if d.get("hosting") else "limpo")
                out[d["query"]] = {"pais": d.get("country", "?"), "cc": d.get("countryCode", "?"), "risco": risco, "movel": bool(d.get("mobile"))}
        except Exception as e:
            log("Consulta de pais/VPN falhou (%s). Os proxies entram sem essa informacao." % e)
            break
        if k + 100 < len(ips):
            time.sleep(4.5)      # limite do servico: 15 consultas em lote por minuto
    return out


def parse_list(text):
    found = []
    for ln in (text or "").splitlines():
        for tok in re.split(r"[\s,;]+", ln.strip()):
            tok = tok.replace("socks5://", "").replace("socks4://", "").replace("http://", "").strip("/")
            if parse_addr(tok):
                found.append(tok)
    return list(dict.fromkeys(found))


RISK_ORDER = {"limpo": 0, "": 1, "datacenter": 2, "vpn/proxy": 3}


def import_proxies(text, country, only_clean, max_test=8000, keep=200):
    """Testa a lista (em paralelo), descobre pais e risco de VPN, guarda os melhores: limpos primeiro, depois mais rapidos."""
    from concurrent.futures import ThreadPoolExecutor
    try:
        all_found = parse_list(text)
        cands = all_found[:max_test]
        if not cands:
            log("Nenhum IP:porta valido encontrado no arquivo/lista.")
            return
        if len(all_found) > len(cands):
            log("A lista tem %d IP:porta validos; testando os primeiros %d (limite por vez)." % (len(all_found), len(cands)))
        else:
            log("Testando %d proxies (pode levar alguns minutos; a maioria de lista publica esta morta, isso e normal)..." % len(cands))

        def t(a):
            h, p = parse_addr(a)
            return a, test_socks5(h, p, timeout=3.0)
        good = []
        done = 0
        lock = threading.Lock()
        with ThreadPoolExecutor(max_workers=150) as ex:
            for a, (ok, ms, note) in ex.map(t, cands):
                if ok:
                    good.append((a, ms))
                with lock:
                    done += 1
                    if done % 500 == 0 or done == len(cands):
                        log("Testado %d de %d (%d funcionando ate agora)..." % (done, len(cands), len(good)))
        log("Funcionam (SOCKS5 sem senha): %d de %d." % (len(good), len(cands)))
        geo = geo_lookup([a.rsplit(":", 1)[0] for a, _ in good])
        rows = []
        for a, ms in good:
            g = geo.get(a.rsplit(":", 1)[0], {})
            cc, risco = g.get("cc", ""), g.get("risco", "")
            if country and cc.lower() != country.lower():
                continue
            if only_clean and risco not in ("limpo",):
                continue
            rows.append({"addr": a, "ok": True, "ms": ms, "cc": cc, "pais": g.get("pais", ""), "risco": risco,
                         "note": "%d ms" % ms})
        rows.sort(key=lambda r: (RISK_ORDER.get(r["risco"], 1), r["ms"]))
        rows = rows[:keep]
        conf = load_conf()
        have = {x["addr"]: x for x in conf.setdefault("proxies", [])}
        for r in rows:
            have[r["addr"]] = r
        conf["proxies"] = sorted(have.values(), key=lambda r: (RISK_ORDER.get(r.get("risco", ""), 1), r.get("ms", 9999)))
        save_conf(conf)
        n_clean = sum(1 for r in rows if r["risco"] == "limpo")
        log("Adicionados %d (limpos: %d). Os melhores aparecem primeiro; toque em 'Usar em todos'." % (len(rows), n_clean))
        if geo == {} and good:
            log("Aviso: sem informacao de pais/VPN (consulta falhou); ordenei so pela velocidade.")
    except Exception as e:
        log("ERRO na importacao: %s" % e)
    finally:
        state["busy"] = False; state["done"] = True


SOURCES = [
    "https://raw.githubusercontent.com/TheSpeedX/SOCKS-List/master/socks5.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks5.txt",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/socks5/data.txt",
    "https://raw.githubusercontent.com/ALIILAPRO/Proxy/main/socks5.txt",
]
COUNTRY = "https://cdn.jsdelivr.net/gh/proxyscrape/free-proxy-list@main/proxies/countries/%s/socks5/data.txt"


def fetch_list(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "IFS-Atualizador"})
        with urllib.request.urlopen(req, timeout=20) as r:
            txt = r.read(3_000_000).decode("utf-8", "ignore")
        out = []
        for ln in txt.splitlines():
            ln = ln.strip().replace("socks5://", "")
            if parse_addr(ln):
                out.append(ln)
        return out
    except Exception as e:
        log("Lista indisponivel (%s): %s" % (url.split("/")[2], e))
        return []


def search_proxies(country, want=5, max_test=300):
    """Baixa listas publicas do GitHub, testa em paralelo e guarda ate 'want' proxies que funcionam (os mais rapidos)."""
    import random
    from concurrent.futures import ThreadPoolExecutor
    try:
        urls = [COUNTRY % country.lower()] if re.fullmatch(r"[A-Za-z]{2}", country or "") else SOURCES
        cands = []
        for u in urls:
            got = fetch_list(u)
            log("%s: %d candidatos" % (u.split("/")[2] + "/" + u.split("/")[4], len(got)))
            cands += got
        cands = list(dict.fromkeys(cands))
        random.shuffle(cands)
        cands = cands[:max_test]
        if not cands:
            log("Nenhum candidato. Confira a internet do Termux ou tente outro pais.")
            return
        log("Testando %d proxies (pode levar ~1 minuto)..." % len(cands))

        def t(a):
            h, p = parse_addr(a)
            return a, test_socks5(h, p, timeout=4.0)
        good = []
        with ThreadPoolExecutor(max_workers=40) as ex:
            for a, (ok, ms, note) in ex.map(t, cands):
                if ok:
                    good.append((ms, a))
        good.sort()
        conf = load_conf()
        lst = conf.setdefault("proxies", [])
        have = {x["addr"] for x in lst}
        added = 0
        for ms, a in good:
            if added >= want:
                break
            if a not in have:
                lst.append({"addr": a, "ok": True, "note": "%d ms (lista publica)" % ms}); added += 1
        save_conf(conf)
        log("Funcionando: %d. Adicionados %d a lista. Escolha um e toque em 'Usar em todos'." % (len(good), added))
    except Exception as e:
        log("ERRO na busca: %s" % e)
    finally:
        state["busy"] = False; state["done"] = True


PAGE = """<!doctype html><html lang="pt-br"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>IFS Atualizador</title>
<style>
:root{color-scheme:dark}
*{box-sizing:border-box}
body{background:#0e0f14;color:#eee;font-family:system-ui,sans-serif;max-width:620px;margin:0 auto;padding:14px 14px 40px;font-size:16px;line-height:1.35}
h1{font-size:20px;margin:6px 0 2px}
h2{font-size:15px;margin:0 0 4px;color:#4DD0E1;letter-spacing:.3px}
.sub{color:#9a9aa3;font-size:13px;margin:0 0 14px}
.card{background:#1b1c23;border-radius:14px;padding:16px;margin:12px 0}
.status{background:#14161c;border:1px solid #2a2c38;border-radius:14px;padding:12px 14px;margin:10px 0}
.status b{font-size:15px}
label{display:block;font-size:14px;margin:12px 0 4px;color:#d8d8de}
.help{color:#8a8a93;font-size:12.5px;margin:2px 0 0}
input[type=file],input[type=text],textarea{width:100%%;padding:12px;background:#262833;color:#eee;border:1px solid #33343f;border-radius:10px;font-size:15px}
textarea{resize:vertical}
button{background:#4DD0E1;color:#001;border:0;border-radius:10px;padding:14px 16px;font-weight:700;width:100%%;margin-top:12px;font-size:16px;min-height:48px}
button.secondary{background:#2a2c38;color:#eee}
button.warn{background:#FACC15;color:#001}
button.danger{background:#EF4444;color:#fff}
button.small{width:auto;padding:8px 14px;margin:6px 6px 0 0;min-height:40px;font-size:14px}
.row{display:flex;flex-wrap:wrap;gap:8px}
.chk{display:flex;align-items:center;gap:8px;font-size:14px;margin:12px 0;color:#d8d8de}
.chk input{width:20px;height:20px}
details{margin-top:10px;border-top:1px solid #2a2c38;padding-top:4px}
summary{cursor:pointer;color:#9a9aa3;font-size:14px;padding:8px 0;list-style:none}
summary::-webkit-details-marker{display:none}
summary:before{content:"▸ ";color:#4DD0E1}
details[open] summary:before{content:"▾ "}
pre{background:#000;padding:10px;border-radius:10px;max-height:220px;overflow:auto;white-space:pre-wrap;font-size:12px;margin:8px 0 0}
.px{display:flex;justify-content:space-between;align-items:center;gap:8px;background:#262833;border-radius:10px;padding:10px 12px;margin:8px 0}
.px b{font-size:14px}
.px small{display:block;color:#9a9aa3}
.ok{color:#4ADE80}.bad{color:#F87171}
hr{border:0;border-top:1px solid #2a2c38;margin:14px 0}
</style>
<h1>IFS Atualizador</h1>
<p class="sub">Pagina local (so este aparelho). %(found)s</p>

<div class="status"><b>%(status)s</b><pre>%(log)s</pre></div>

<div class="card">
<h2>ENVIAR ATUALIZACAO</h2>
<p class="help">Escolha o arquivo novo do mod e envie. Se o jogo estiver aberto com "Receber atualizacao" ligado, ele vai direto pro mod; senao, cai na pasta mods.</p>
<form method="post" action="/enviar?t=%(t)s" enctype="multipart/form-data">
<label>Arquivo (.jar ou .zip do codigo-fonte)</label>
<input type="file" name="arquivo" accept=".jar,.zip" required>
<label>Codigo do mod</label>
<input type="text" name="codigo" value="%(codigo)s" placeholder="cole o codigo do Hub > Sistema" autocomplete="off">
<p class="help">Aparece no jogo quando voce liga "Receber atualizacao" (Hub > Sistema). Deixe vazio pra instalar direto na pasta mods.</p>
<details>
<summary>Avancado (pasta mods, endereco, GitHub)</summary>
<label>Endereco do jogo</label>
<input type="text" name="host" value="%(host)s">
<label>Pasta mods (so usada se o codigo ficar vazio)</label>
<input type="text" name="mods" value="%(mods)s">
<label>Repositorio do GitHub (dono/nome)</label>
<input type="text" name="repo" value="%(repo)s" placeholder="seuusuario/ifs-client">
<label class="chk"><input type="checkbox" name="publicar" value="1" %(pubchk)s> Depois de compilar, publicar no GitHub (todo mundo recebe aviso e atualiza)</label>
<label>Pasta local do SITE IFS CLIENT (repo clonado no Termux)</label>
<input type="text" name="site_repo" value="%(site_repo)s" placeholder="/data/data/com.termux/files/home/ifs-client-site">
<label class="chk"><input type="checkbox" name="pubworkerchk" value="1" %(pubworkerchk)s> Depois de compilar, publicar no servidor central (worker) e atualizar o SITE IFS CLIENT sozinho</label>
<p class="help">Usa o mesmo worker/token configurados na secao de proxy abaixo. Atualiza versions.json no repositorio do site e manda (git push) - precisa do git ja configurado com usuario/token no Termux.</p>
</details>
<button>Enviar / Atualizar</button>
</form>
</div>

<div class="card">
<h2>PROXY (SOCKS5)</h2>
<p class="help">Testa e guarda proxies SOCKS5 sem senha. "Usar" manda pro mod de todos os seus aparelhos; vale na proxima conexao a um servidor.</p>
<details open>
<summary>Buscar listas publicas no GitHub</summary>
<form method="post" action="/proxy?t=%(t)s">
<label>Pais (2 letras, opcional)</label>
<input type="text" name="pais" maxlength="2" placeholder="us, de, jp... (vazio = qualquer)">
<p class="help">Proxies publicos sao de desconhecidos: eles veem seu trafego e muitos servidores bloqueiam. O teste so mostra se conecta, nao se e seguro.</p>
<button name="acao" value="buscar" class="warn">Buscar proxies que funcionam</button>
</form>
</details>
<details>
<summary>Importar sua propria lista (arquivo ou colar)</summary>
<p class="help">Cole ou envie uma lista grande de IP:porta (uma por linha, pode ter lixo junto que ele filtra). Testa tudo e guarda so o que funcionar.</p>
<form method="post" action="/importar?t=%(t)s" enctype="multipart/form-data">
<label>Arquivo .txt (opcional)</label>
<input type="file" name="arquivo" accept=".txt,.csv">
<label>Ou colar aqui</label>
<textarea name="lista" rows="4" placeholder="1.2.3.4:1080&#10;5.6.7.8:8080"></textarea>
<label>Pais (2 letras, opcional)</label>
<input type="text" name="pais" maxlength="2" placeholder="us, de, jp... (vazio = qualquer)">
<label class="chk"><input type="checkbox" name="limpo" value="1"> So guardar os que ja testaram OK (descarta o resto da lista)</label>
<button class="warn">Importar e testar</button>
</form>
</details>
<details>
<summary>Outros aparelhos</summary>
<form method="post" action="/proxy?t=%(t)s">
<label>Um por linha: IP codigo-do-mod</label>
<textarea name="outros" rows="3">%(outros)s</textarea>
<button name="acao" value="salvar" class="secondary">Salvar aparelhos</button>
</form>
</details>
<hr>
%(proxies)s
<button name="acao" value="off" form="offform" class="danger">Desligar proxy em todos</button>
<form id="offform" method="post" action="/proxy?t=%(t)s" style="display:none"></form>
</div>

<div class="card">
<h2>PUBLICAR PARA TODO MUNDO</h2>
<p class="help">Envia so a lista de proxies (nada de dados pessoais) para o seu servidor do IFS; todo cliente baixa na aba Proxy do mod. Nao aparece em site nenhum, so dentro do mod.</p>
<form method="post" action="/proxy?t=%(t)s">
<label>URL do seu servidor (Cloudflare Worker)</label>
<input type="text" name="worker" value="%(worker)s" placeholder="https://seu-worker.workers.dev">
<label>Token de administrador</label>
<input type="text" name="admin_token" value="%(admin_token)s" placeholder="o mesmo do wrangler secret put ADMIN_TOKEN">
<button name="acao" value="publicar">Publicar proxies para todos os clientes</button>
</form>
</div>
%(refresh)s</html>"""


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        b = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _ok_token(self):
        q = parse_qs(urlparse(self.path).query)
        return q.get("t", [""])[0] == TOKEN

    def do_GET(self):
        if not self._ok_token():
            return self._send(403, "Abra o link completo que o Termux mostrou (com ?t=...).")
        conf = load_conf()
        refresh = '<script>setTimeout(()=>location.reload(),2500)</script>' if state["busy"] else ""
        status = "Trabalhando..." if state["busy"] else ("Pronto. Reinicie o jogo." if state["done"] else "Aguardando arquivo.")
        host = conf.get("host", "127.0.0.1")
        fp = find_mod(host)
        found = ("Servidor do mod encontrado em %s:%d." % (host, fp)) if fp else "Servidor do mod NAO encontrado: abra o jogo e ligue 'Receber atualizacao' no Hub (aba Rede)."
        rows = ""
        for i, px in enumerate(conf.get("proxies", [])):
            ok = px.get("ok")
            meta = html.escape((("%s %s" % (px.get("cc", ""), px.get("risco", ""))).strip() + " " + px.get("note", "")).strip())
            rows += ('<div class="px"><div><b class="%s">%s</b><small>%s</small></div>'
                     '<form method="post" action="/proxy?t=%s" class="row" style="margin:0">'
                     '<input type="hidden" name="addr" value="%s">'
                     '<button name="acao" value="use" class="small" style="background:#4ADE80">Usar</button>'
                     '<button name="acao" value="test" class="small secondary">Testar</button>'
                     '<button name="acao" value="del" class="small danger">Remover</button></form></div>') % (
                "ok" if ok else "bad", html.escape(px["addr"]), meta, TOKEN, html.escape(px["addr"], quote=True))
        if not rows:
            rows = '<p class="help">Nenhum proxy na lista ainda.</p>'
        self._send(200, PAGE % {"t": TOKEN, "proxies": rows, "outros": html.escape(conf.get("outros", "")), "mods": html.escape(conf.get("mods", DEFAULT_MODS), quote=True), "status": status,
                                "codigo": html.escape(conf.get("codigo", ""), quote=True), "repo": html.escape(conf.get("repo", ""), quote=True), "pubchk": "checked" if conf.get("publicar") else "", "host": html.escape(host, quote=True), "found": html.escape(found),
                                "log": html.escape("\n".join(state["log"][-80:])), "refresh": refresh, "limpochk": "checked" if conf.get("limpo_padrao", True) else "",
                                "worker": html.escape(conf.get("worker", ""), quote=True), "admin_token": html.escape(conf.get("admin_token", ""), quote=True),
                                "site_repo": html.escape(conf.get("site_repo", ""), quote=True), "pubworkerchk": "checked" if conf.get("pubworker") else ""})

    def do_proxy(self):
        n = int(self.headers.get("Content-Length", "0"))
        form = parse_qs(self.rfile.read(min(n, 20000)).decode("utf-8", "ignore"))
        acao = form.get("acao", [""])[0]
        addr = form.get("addr", [""])[0].strip()
        conf = load_conf()
        lst = conf.setdefault("proxies", [])
        state["log"].clear()
        if "outros" in form:
            conf["outros"] = form["outros"][0]
        if "worker" in form:
            conf["worker"] = form["worker"][0].strip()
        if "admin_token" in form:
            conf["admin_token"] = form["admin_token"][0].strip()
        if acao == "publicar":
            try:
                n = publish_proxies_to_worker(conf)
                log("Publicado: %d proxy(s) ja aparecem na aba Proxy de todo mundo que usa o mod." % n)
            except Exception as e:
                log("ERRO ao publicar: %s" % e)
        elif acao in ("add", "test", "use", "del"):
            pa = parse_addr(addr)
            if not pa:
                log("ERRO: use o formato IP:porta (ex.: 1.2.3.4:1080).")
            else:
                key = "%s:%d" % pa
                if acao == "del":
                    conf["proxies"] = [x for x in lst if x["addr"] != key]
                    log("Removido %s." % key)
                else:
                    ok, ms, note = test_socks5(pa[0], pa[1])
                    note = ("%d ms" % ms) if ok else note
                    ent = next((x for x in lst if x["addr"] == key), None)
                    if ent is None:
                        if acao == "add" and not ok:
                            log("Proxy %s NAO entrou na lista: %s" % (key, note))
                        else:
                            lst.append({"addr": key, "ok": ok, "note": note}); ent = lst[-1]
                    if ent is not None:
                        ent["ok"], ent["note"] = ok, note
                        log("%s: %s" % (key, "funcionando (%s)" % note if ok else note))
                    if acao == "add" and ok:
                        log("Adicionado. Toque em 'Usar em todos' para ativar.")
                    if acao == "use":
                        if not ok:
                            log("Nao enviei: o proxy nao esta funcionando.")
                        else:
                            n = push_proxy("on\nsocks5\n%s\n%d" % pa, conf)
                            log("Pronto: enviado a %d aparelho(s). Entre em um servidor para usar." % n if n else "Nenhum aparelho recebeu.")
        elif acao == "buscar":
            if state["busy"]:
                log("Ja tem uma tarefa em andamento.")
            else:
                state["busy"] = True; state["done"] = False
                threading.Thread(target=search_proxies, args=(form.get("pais", [""])[0].strip(),), daemon=True).start()
                log("Buscando listas publicas no GitHub...")
        elif acao == "off":
            n = push_proxy("off\nsocks5\n-\n0", conf)
            log("Proxy desligado em %d aparelho(s)." % n)
        save_conf(conf)
        self.send_response(303)
        self.send_header("Location", "/?t=" + TOKEN)
        self.end_headers()

    def do_importar(self):
        n = int(self.headers.get("Content-Length", "0"))
        if n <= 0 or n > 5_000_000:
            return self._send(413, "Arquivo vazio ou grande demais (max 5 MB).")
        if state["busy"]:
            return self._send(409, "Ja tem uma tarefa em andamento.")
        raw = self.rfile.read(n)
        msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
        text, pais, limpo = "", "", False
        for part in msg.iter_parts():
            nm = part.get_param("name", header="content-disposition")
            val = (part.get_payload(decode=True) or b"").decode("utf-8", "ignore")
            if nm in ("arquivo", "lista"):
                text += "\n" + val
            elif nm == "pais":
                pais = val.strip()[:2]
            elif nm == "limpo":
                limpo = True
        state["log"].clear(); state["busy"] = True; state["done"] = False
        threading.Thread(target=import_proxies, args=(text, pais if re.fullmatch(r"[A-Za-z]{2}", pais) else "", limpo), daemon=True).start()
        self.send_response(303)
        self.send_header("Location", "/?t=" + TOKEN)
        self.end_headers()

    def do_POST(self):
        if urlparse(self.path).path == "/importar" and self._ok_token():
            return self.do_importar()
        if urlparse(self.path).path == "/proxy" and self._ok_token():
            return self.do_proxy()
        if not urlparse(self.path).path == "/enviar" or not self._ok_token():
            return self._send(403, "Codigo invalido.")
        if state["busy"]:
            return self._send(409, "Ja tem uma atualizacao em andamento.")
        n = int(self.headers.get("Content-Length", "0"))
        if n <= 0 or n > MAX:
            return self._send(413, "Arquivo vazio ou grande demais.")
        raw = self.rfile.read(n)
        msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + self.headers["Content-Type"].encode() + b"\r\n\r\n" + raw)
        fname, data, mods, codigo, host = "", b"", DEFAULT_MODS, "", "127.0.0.1"
        repo, publicar, site_repo, pubworker = "", False, "", False
        for part in msg.iter_parts():
            nm = part.get_param("name", header="content-disposition")
            if nm == "arquivo":
                fname = os.path.basename(part.get_filename() or "")
                data = part.get_payload(decode=True) or b""
            elif nm == "codigo":
                codigo = (part.get_payload(decode=True) or b"").decode("utf-8", "ignore").strip()
            elif nm == "host":
                host = (part.get_payload(decode=True) or b"").decode("utf-8", "ignore").strip() or "127.0.0.1"
            elif nm == "repo":
                repo = (part.get_payload(decode=True) or b"").decode("utf-8", "ignore").strip()
            elif nm == "publicar":
                publicar = True
            elif nm == "site_repo":
                site_repo = (part.get_payload(decode=True) or b"").decode("utf-8", "ignore").strip()
            elif nm == "pubworkerchk":
                pubworker = True
            elif nm == "mods":
                mods = (part.get_payload(decode=True) or b"").decode("utf-8", "ignore").strip() or DEFAULT_MODS
        if not fname or not data:
            return self._send(400, "Nenhum arquivo.")
        conf = load_conf(); conf["mods"] = mods; conf["codigo"] = codigo; conf["host"] = host; conf["repo"] = repo; conf["publicar"] = publicar
        conf["site_repo"] = site_repo; conf["pubworker"] = pubworker; save_conf(conf)
        target = {"mods": mods, "token": codigo, "host": host}
        state["log"].clear(); state["busy"] = True; state["done"] = False
        low = fname.lower()
        if low.endswith(".jar"):
            threading.Thread(target=work_jar, args=(data, fname, target), daemon=True).start()
        elif low.endswith(".zip"):
            threading.Thread(target=work_zip, args=(data, fname, target), daemon=True).start()
        else:
            state["busy"] = False
            log("ERRO: envie um .jar ou um .zip.")
        self.send_response(303)
        self.send_header("Location", "/?t=" + TOKEN)
        self.end_headers()


def main():
    global DEFAULT_MODS
    ap = argparse.ArgumentParser()
    ap.add_argument("--mods", default=load_conf().get("mods", DEFAULT_MODS))
    ap.add_argument("--porta", type=int, default=8080)
    a = ap.parse_args()
    DEFAULT_MODS = a.mods
    srv = ThreadingHTTPServer(("127.0.0.1", a.porta), H)
    print("\nIFS Atualizador pronto. Abra no navegador do celular:\n\n   http://localhost:%d/?t=%s\n\n(Ctrl+C para parar)\n" % (a.porta, TOKEN), flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
