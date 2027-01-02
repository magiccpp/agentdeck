"""The certificate the web server uses for https, made with the openssl program.

There are two: a certificate authority of this computer's own (ca.crt), which is what a phone is
told to trust, once; and the server's certificate, signed by it for the addresses this computer
has, made anew when those change or it runs out. The authority is limited to private addresses and
this computer's name, so a phone that trusts it does not take it for any other site's.
"""
import hashlib
import ipaddress
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import time

from . import sources as src

# 100.64/10 is Tailscale's
NETS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
                                          "169.254.0.0/16", "127.0.0.0/8")]
DAYS = 397              # iOS refuses server certificates that are valid for much longer


def folder():
    d = os.path.join(src.config_dir(), "web-tls")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def ca_file():
    return os.path.join(folder(), "ca.crt")


def _openssl(*args):
    r = subprocess.run(["openssl"] + list(args), capture_output=True, text=True, timeout=30)
    if r.returncode:
        raise OSError("openssl: " + (r.stderr.strip().split("\n") or ["failed"])[-1])


def _key(path):
    old = os.umask(0o077)
    try:
        _openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", path)
    finally:
        os.umask(old)


def _conf(path, text):
    with open(path, "w") as f:
        f.write(text)
    return path


def host_name():
    """This computer's name as it can stand in a certificate."""
    return re.sub(r"[^a-z0-9-]", "-", socket.gethostname().split(".")[0].lower()).strip("-") or "agentdeck"


def _make_ca(d):
    """Written under other names and put in place at the end: a half-made one is never used."""
    key, crt, host = os.path.join(d, "ca.key"), os.path.join(d, "ca.crt"), host_name()
    _key(key + ".new")
    names = ["DNS.%d=%s" % (i, n) for i, n in enumerate(("localhost", "local", host))]
    names += ["IP.%d=%s/%s" % (i, n.network_address, n.netmask) for i, n in enumerate(NETS)]
    cnf = _conf(os.path.join(d, "ca.cnf"), "\n".join([
        "[req]", "prompt=no", "distinguished_name=dn", "x509_extensions=ext",
        "[dn]", "O=AgentDeck", "CN=AgentDeck on %s" % host[:40],
        "[ext]", "basicConstraints=critical,CA:true,pathlen:0", "keyUsage=critical,keyCertSign,cRLSign",
        "subjectKeyIdentifier=hash", "nameConstraints=@only", "[only]"] + ["permitted;" + n for n in names]) + "\n")
    _openssl("req", "-x509", "-new", "-key", key + ".new", "-sha256", "-days", "3650", "-config", cnf,
             "-set_serial", "0x" + secrets.token_hex(15), "-out", crt + ".new")
    os.replace(key + ".new", key)
    os.replace(crt + ".new", crt)


def own():
    """(certificate file, key file) the user brought along, e.g. from a company's authority: own.crt
    (with its intermediates) and own.key in the folder, or links to them. None if there is neither."""
    pair = tuple(os.path.join(folder(), n) for n in ("own.crt", "own.key"))
    return pair if any(os.path.lexists(p) for p in pair) else None


def own_name():
    """The first host name in the user's own certificate, or ''. If there are only names like
    *.example.com: this computer's name in that domain."""
    pair = own()
    if not pair:
        return ""
    try:
        r = subprocess.run(["openssl", "x509", "-in", pair[0], "-noout", "-ext", "subjectAltName"],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return ""
    names = re.findall(r"DNS:([\w.*-]+)", r.stdout)
    return next((n for n in names if "*" not in n), names[0].replace("*", host_name(), 1) if names else "")


def context(addresses):
    """What the server speaks https with. Raises OSError, with a reason to show, if that cannot be done."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2

    def locked():                           # openssl would ask for it on a terminal nobody looks at
        raise OSError("the key has a passphrase; without one: openssl pkey -in KEY -out own.key")
    pair = ensure(addresses)
    try:
        ctx.load_cert_chain(*pair, password=locked)
    except ssl.SSLError as e:
        why = "the key does not belong to the certificate" if e.reason in (
            "KEY_VALUES_MISMATCH", "KEY_TYPE_MISMATCH", "NO_CERTIFICATE_ASSIGNED") else e.reason or e
        raise OSError("%s, %s: %s" % (pair + (why,)))
    return ctx


def ensure(addresses):
    """(certificate file, key file) for these IPv4 addresses, or the user's own. Raises OSError if that
    cannot be done."""
    if own():
        for p in own():
            if not os.access(p, os.R_OK):
                raise OSError(("cannot read " if os.path.exists(p) else "there is no ") + p)
        return own()
    if not shutil.which("openssl"):
        raise OSError("https needs openssl (sudo apt install openssl)")
    d = folder()
    crt, key, note = (os.path.join(d, n) for n in ("server.crt", "server.key", "server.for"))
    if not (os.path.exists(ca_file()) and os.path.exists(os.path.join(d, "ca.key"))):
        _make_ca(d)
    host = host_name()
    ips = sorted({"127.0.0.1"} | {a for a in addresses if any(ipaddress.ip_address(a) in n for n in NETS)})
    want = " ".join([fingerprint()[:16], host] + ips)
    try:
        with open(note) as f:
            if f.read() == want and time.time() - os.stat(crt).st_mtime < (DAYS - 30) * 86400 and os.path.exists(key):
                return crt, key
    except OSError:
        pass
    _key(key + ".new")
    names = ["DNS:" + n for n in ("localhost", host, host + ".local")] + ["IP:" + a for a in ips]
    cnf = _conf(os.path.join(d, "server.cnf"), "\n".join([
        "[req]", "prompt=no", "distinguished_name=dn", "[dn]", "O=AgentDeck", "CN=" + host[:60],
        "[ext]", "basicConstraints=critical,CA:false", "keyUsage=critical,digitalSignature", "extendedKeyUsage=serverAuth",
        "subjectKeyIdentifier=hash", "authorityKeyIdentifier=keyid", "subjectAltName=" + ",".join(names)]) + "\n")
    csr = os.path.join(d, "server.csr")
    _openssl("req", "-new", "-key", key + ".new", "-sha256", "-config", cnf, "-out", csr)
    _openssl("x509", "-req", "-in", csr, "-CA", ca_file(), "-CAkey", os.path.join(d, "ca.key"), "-sha256",
             "-set_serial", "0x" + secrets.token_hex(15), "-days", str(DAYS), "-extfile", cnf, "-extensions", "ext",
             "-out", crt + ".new")
    os.replace(key + ".new", key)
    os.replace(crt + ".new", crt)
    _conf(note, want)
    return crt, key


def fingerprint():
    """SHA-256 of the authority's certificate, as a phone shows it before it is installed."""
    with open(ca_file()) as f:
        return hashlib.sha256(ssl.PEM_cert_to_DER_cert(f.read())).hexdigest().upper()
