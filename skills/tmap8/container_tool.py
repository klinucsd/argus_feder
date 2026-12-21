"""Install a program from its public container image, without Docker or root.

A skill that needs an external program carries a copy of this file and describes
the program with a Tool. `ensure()` returns at once when the program is already
installed; otherwise it downloads the image from Docker Hub, unpacks only the
directories listed, and adds the system libraries the host lacks from the image.

Programs go under ~/.cache/feder-tools (or $FEDER_TOOLS_DIR). They are not kept
across a pod restart: the next use installs them again.
"""
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from dataclasses import dataclass

REGISTRY = "https://registry-1.docker.io"
SYSLIB = ("lib64/", "usr/lib64/", "lib/x86_64-linux-gnu/", "usr/lib/x86_64-linux-gnu/")
# The host's own C and C++ runtimes are always used, never the image's.
CORE = ("libc.so", "libm.so", "libdl.so", "libpthread.so", "librt.so",
        "ld-linux", "libresolv.so", "libgcc_s.so", "libstdc++.so")
ACCEPT = ",".join((
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json"))


class InstallError(RuntimeError):
    """The program could not be installed; the message says why."""


@dataclass(frozen=True)
class Tool:
    name: str          # directory name under the tools folder
    repo: str          # Docker Hub repository
    tag: str           # human-readable version
    digest: str        # sha256 of that tag's manifest: the exact version used
    exe: str           # path of the executable inside the image
    keep: tuple        # directories to unpack
    disk_gb: float     # free space needed


def tools_dir():
    return os.path.expanduser(os.environ.get("FEDER_TOOLS_DIR", "~/.cache/feder-tools"))


def home(tool):
    return os.path.join(tools_dir(), f"{tool.name}-{tool.tag}")


def is_installed(tool):
    return os.path.exists(os.path.join(home(tool), "INSTALLED.json"))


def _env(dirs):
    """The caller's environment, set up for a program from another image.

    LD_PRELOAD is dropped: the ARGUS kernel preloads an XRootD library into every
    child process, and a shell script such as ldd deadlocks with it loaded.
    """
    env = {k: v for k, v in os.environ.items() if k != "LD_PRELOAD"}
    env["LD_LIBRARY_PATH"] = ":".join(dirs)
    return env


def environment(tool):
    """The environment to run the program in. Applies to that process only."""
    with open(os.path.join(home(tool), "INSTALLED.json"), encoding="utf-8") as fh:
        dirs = json.load(fh)["library_dirs"]
    return _env([os.path.join(home(tool), d) for d in dirs])


def ensure(tool):
    """Install `tool` if it is missing. Returns the path of its executable."""
    exe = os.path.join(home(tool), tool.exe)
    if is_installed(tool):
        return exe
    os.makedirs(tools_dir(), exist_ok=True)
    with open(home(tool) + ".lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)      # a second caller waits, then reuses
        if not is_installed(tool):
            _install(tool)
    return exe


class _Hashing:
    """A stream that hashes what is read from it, so the download is verified."""
    def __init__(self, raw):
        self.raw, self.sha = raw, hashlib.sha256()

    def read(self, n=-1):
        b = self.raw.read(n)
        self.sha.update(b)
        return b


def _open(url, token, accept=None):
    headers = {"Authorization": f"Bearer {token}"}
    if accept:
        headers["Accept"] = accept
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120)


def _manifest(repo, ref, token):
    with _open(f"{REGISTRY}/v2/{repo}/manifests/{ref}", token, ACCEPT) as r:
        body = r.read()
    if "sha256:" + hashlib.sha256(body).hexdigest() != ref:
        raise InstallError(f"{repo}: the image manifest does not match its checksum")
    return json.loads(body)


def _unpack(tool, dest):
    with urllib.request.urlopen(
            "https://auth.docker.io/token?service=registry.docker.io"
            f"&scope=repository:{tool.repo}:pull", timeout=60) as r:
        token = json.load(r)["token"]
    m = _manifest(tool.repo, tool.digest, token)
    if "manifests" in m:
        ref = next(x["digest"] for x in m["manifests"]
                   if (x.get("platform") or {}).get("architecture") == "amd64")
        m = _manifest(tool.repo, ref, token)
    keep = tuple(k.strip("/") + "/" for k in tool.keep) + SYSLIB
    for layer in m["layers"]:
        with _open(f"{REGISTRY}/v2/{tool.repo}/blobs/{layer['digest']}", token) as resp:
            stream = _Hashing(resp)
            with tarfile.open(fileobj=stream, mode="r|*") as tf:
                for mem in tf:
                    name = mem.name[2:] if mem.name.startswith("./") else mem.name
                    if not name.startswith(keep) or mem.isdev():
                        continue
                    base = os.path.basename(name)
                    if base.startswith(".wh."):       # deleted by a later layer
                        gone = os.path.join(dest, os.path.dirname(name), base[4:])
                        if os.path.isdir(gone) and not os.path.islink(gone):
                            shutil.rmtree(gone)
                        elif os.path.lexists(gone):
                            os.remove(gone)
                        continue
                    mem.name = name
                    tf.extract(mem, dest, set_attrs=False, filter="tar")
                    if mem.isreg():
                        os.chmod(os.path.join(dest, name),
                                 0o755 if mem.mode & 0o100 else 0o644)
            while stream.read(1 << 20):
                pass
            if "sha256:" + stream.sha.hexdigest() != layer["digest"]:
                raise InstallError(f"{tool.repo}: a downloaded layer is damaged; try again")


def _resolve(tool, dest):
    """Library directories to use, after adding what the host is missing."""
    system = tuple(os.path.join(dest, d) for d in SYSLIB)
    dirs = sorted({r for r, _, fs in os.walk(dest)
                   if not (r + "/").startswith(system) and any(".so" in f for f in fs)})
    extra = os.path.join(dest, "lib-extra")
    os.makedirs(extra, exist_ok=True)
    for _ in range(20):
        try:
            out = subprocess.run(["ldd", os.path.join(dest, tool.exe)],
                                 env=_env([extra] + dirs), capture_output=True,
                                 text=True, check=False, timeout=60).stdout
        except subprocess.TimeoutExpired:
            raise InstallError(f"{tool.name}: checking its libraries did not finish") from None
        missing = sorted({x.split()[0] for x in out.splitlines() if "not found" in x})
        if not missing:
            break
        for lib in missing:
            src = next((os.path.join(d, lib) for d in system
                        if os.path.exists(os.path.join(d, lib))), None)
            if src is None or lib.startswith(CORE):
                raise InstallError(f"{tool.name} needs {lib}, which is not available here")
            shutil.copy2(os.path.realpath(src), os.path.join(extra, lib))
    else:
        raise InstallError(f"{tool.name}: its libraries could not be resolved")
    for d in ("lib64", "lib", "usr"):                 # only a source to copy from
        if not any(k.startswith(d + "/") for k in tool.keep):
            shutil.rmtree(os.path.join(dest, d), ignore_errors=True)
    return [os.path.relpath(d, dest) for d in [extra] + dirs]


def _install(tool):
    free = shutil.disk_usage(tools_dir()).free / 1e9
    if free < tool.disk_gb:
        raise InstallError(f"{tool.name} needs {tool.disk_gb:g} GB of free disk in "
                           f"{tools_dir()}; {free:.1f} GB is free")
    part = home(tool) + ".part"
    shutil.rmtree(part, ignore_errors=True)
    t0 = time.time()
    print(f"installing {tool.name} {tool.tag} (first use in this session)",
          file=sys.stderr, flush=True)
    try:
        _unpack(tool, part)
        dirs = _resolve(tool, part)
        with open(os.path.join(part, "INSTALLED.json"), "w", encoding="utf-8") as fh:
            json.dump({"image": f"{tool.repo}:{tool.tag}", "digest": tool.digest,
                       "library_dirs": dirs}, fh, indent=1)
        shutil.rmtree(home(tool), ignore_errors=True)
        os.rename(part, home(tool))
    except (OSError, tarfile.TarError) as e:
        raise InstallError(f"{tool.name} could not be installed from Docker Hub: "
                           f"{type(e).__name__}: {e}") from e
    finally:
        shutil.rmtree(part, ignore_errors=True)
    print(f"installed {tool.name} in {time.time() - t0:.0f} s", file=sys.stderr)
