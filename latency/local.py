"""Two disposable loopback nodes with optional per-node server builds."""
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import uuid

BUILD = "fd9a9d90df25bea1af2c6a85039692e815b894f5"
ARCHIVE = "opensearch-min-2.19.0-linux-x64.tar.gz"
URL = "https://artifacts.opensearch.org/releases/core/opensearch/2.19.0/" + ARCHIVE
SHA = "e009bc2a54ac9deefb8608f307b9a328683644d8916f9da6a0b0681f8bff870c"
HOST = "127.0.0.1"


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify(path, expected):
    digest = sha256(path)
    check(digest == expected, f"Unexpected SHA-256 for {path}: {digest}")


def download(url, path):
    subprocess.run(["curl", "-fsSL", "--retry", "2", "--max-time", "300", "-o", path, url], check=True)


def patch_coordinator(node, java_home):
    # Only modify the private coordinator copy, never the archive or the data node.
    source = "server/src/main/java/org/opensearch/action/search/TransportSearchScrollAction.java"
    patch = Path(__file__).resolve().parents[1] / "proposed-fix.patch"
    verify(patch, "d2cb8e0ff2d74391149469d65cb939ce5c4796fe9a6d17743eba1f10ba5c45fb")
    src = node.parent / source
    src.parent.mkdir(parents=True)
    download(f"https://raw.githubusercontent.com/opensearch-project/OpenSearch/{BUILD}/{source}", src)
    verify(src, "336395d8a11e8368cf6a746fae93281e8fd698ee76749552076145fad679b523")
    # The second diff adds a Java test. Only the first changes the server.
    change = patch.read_bytes().split(b"\ndiff --git ", 1)[0] + b"\n"
    subprocess.run(["patch", "-s", "-p1"], cwd=node.parent, input=change, check=True)
    verify(src, "e0cdd00411b1fa54540b1191dba9bd5424d85eef8fc9e9747fa5e4fec29fc90a")
    jdk = java_home / "bin"
    classes = node.parent / "classes"
    subprocess.run([jdk / "javac", "-proc:none", "-cp", node / "lib/*", "-d", classes, src], check=True)
    subprocess.run([jdk / "jar", "uf", node / "lib/opensearch-2.19.0.jar", "-C", classes, "."], check=True)


def connection(port):
    return http.client.HTTPConnection(HOST, port, timeout=30)


def request(client, path, body=None, method=None, headers=None):
    ndjson = isinstance(body, str)
    data = body if ndjson or body is None else json.dumps(body)
    client.request(method or ("GET" if data is None else "POST"), path, data,
                   {"Content-Type": "application/x-ndjson" if ndjson else "application/json"})
    response = client.getresponse()
    raw = response.read()
    check(200 <= response.status < 300, f"{path}: HTTP {response.status}, {raw[:400]}")
    if headers is not None:
        headers.extend(v for k, v in response.getheaders() if k.lower() == "task_resource_usage")
    return json.loads(raw)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(20)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def unpack(archive, scratch):
    """Stage one distribution for this invocation, never a running node."""
    folder = scratch.resolve() / "distribution"
    folder.mkdir()
    subprocess.run(["tar", "-xzf", archive, "-C", folder], check=True)
    dist, = folder.glob("opensearch-*")
    return dist


def copy_node(dist, folder):
    # Only the JDK is shared (via OPENSEARCH_JAVA_HOME). In particular, don't
    # hard-link the server JAR: the coordinator patch can write it in place.
    node = folder / dist.name
    shutil.copytree(dist, node, symlinks=True,
                    ignore=lambda src, names: {"jdk"} if Path(src) == dist else set())
    return node


@contextlib.contextmanager
def cluster(dist, patched, scratch, *, servers=None, build=BUILD, java_home=None):
    # The historical cleanup and the independent backports are mutually exclusive.
    check(servers is None or (not patched and set(servers) == {"coord", "data"}), "Invalid server overrides")
    java_home = java_home or dist / "jdk"
    cluster_id = "scroll-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="nodes-", dir=scratch) as d, contextlib.ExitStack() as stack:
        base = Path(d).resolve()
        with contextlib.ExitStack() as sockets:
            ports = []
            for _ in range(4):
                s = sockets.enter_context(socket.socket())
                s.bind((HOST, 0))
                ports.append(s.getsockname()[1])
        nodes = {}
        for i, name in enumerate(("data", "coord")):
            folder = base / name
            node = copy_node(dist, folder)
            if servers is not None:
                replacement, digest = servers[name]
                jar = node / "lib" / (node.name + ".jar")
                if replacement:
                    shutil.copyfile(replacement, jar)
                verify(jar, digest)
            if patched and name == "coord":
                patch_coordinator(node, java_home)
            cfg = {"cluster.name": cluster_id, "node.name": name, "network.host": HOST,
                   "http.port": ports[i], "transport.port": ports[i+2], "node.processors": 2,
                   "discovery.seed_hosts": [f"{HOST}:{ports[2]}"],
                   "logger.org.opensearch.wlm.QueryGroupTask": "ERROR",
                   "node.roles": [] if i else ["cluster_manager", "data", "ingest"]}
            if not i:
                cfg["cluster.initial_cluster_manager_nodes"] = ["data"]
            (node / "config/opensearch.yml").write_text(json.dumps(cfg))
            log = stack.enter_context((folder / "console.log").open("w+"))
            env = dict(os.environ, OPENSEARCH_JAVA_HOME=str(java_home),
                       OPENSEARCH_PATH_CONF=str(node / "config"),
                       OPENSEARCH_JAVA_OPTS="-Xms512m -Xmx512m -XX:ActiveProcessorCount=2")
            process = subprocess.Popen([node / "bin/opensearch"], cwd=node, env=env,
                                       stdout=log, stderr=subprocess.STDOUT)
            stack.callback(stop, process)
            nodes[name] = (process, folder / "console.log")
        for _ in range(120):
            for name, (p, path) in nodes.items():
                if p.poll() is not None:
                    raise RuntimeError(f"{name} failed: {path.read_text()[-2000:]}")
            try:
                for i, name in enumerate(nodes):
                    with contextlib.closing(connection(ports[i])) as client:
                        root = request(client, "/")
                        check(root["cluster_name"] == cluster_id and root["name"] == name
                              and root["version"]["build_hash"] == build, "Unexpected node")
                with contextlib.closing(connection(ports[1])) as client:
                    info = request(client, "/_nodes?filter_path=nodes.*.name,nodes.*.roles")
                    roles = {v["name"]: v["roles"] for v in info["nodes"].values()}
                if set(roles) == set(nodes) and roles["coord"] == [] and "data" in roles["data"]:
                    break
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(0.5)
        else:
            raise RuntimeError("Nodes failed to form a cluster")
        yield ports[1], ports[0]
