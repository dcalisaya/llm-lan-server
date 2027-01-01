#!/usr/bin/env bash
# Stage a pinned upstream Ubuntu CUDA candidate without changing the active engine.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $# -le 1 && $(uname -sm) == "Linux x86_64" ]] || exit 2
release=${1:-b13368}
case "$release" in
    b13368)
        engine=ded84158a9ea5af84349398dee449a17ab266584a2aa77ddfd1cf8dd7729cf82
        runtime=c9bd3c9415eecbd5295e160845264d153e6715977be83b3469130d2900f5bc22 ;;
    b13865)
        engine=b07002d32522502867768550378f988748eb9d18c65713643a8db9267c01a5d3
        runtime=19d763c260e9083a5c52da5c901e16bea05b68281898b448ddfd3f50bbee98a5 ;;
    *) echo "Versiones admitidas: b13368, b13865" >&2; exit 2 ;;
esac
for tool in curl tar sha256sum nvidia-smi; do
    command -v "$tool" >/dev/null || { echo "Falta $tool" >&2; exit 1; }
done
nvidia-smi --query-gpu=name,memory.free --format=csv
target="$PWD/.engines/$release-cuda12.8"
verify() {
    local bin=$1/llama-server
    local version
    version=$("$bin" --version 2>&1)
    echo "$version"
    if ! grep -Eq "build ${release#b}([, )]|$)" <<<"$version"; then
        echo "La versión del binario no coincide con $release." >&2
        exit 1
    fi
    local devices
    devices=$("$bin" --list-devices 2>&1)
    echo "$devices"
    grep -Eq 'CUDA[0-9]+:' <<<"$devices"
}
if [[ ! -e "$target" ]]; then
    [[ $(df -Pk . | awk 'END {print $4}') -ge 4194304 ]] || { echo "Se requieren 4 GiB libres"; exit 1; }
    mkdir -p .engines
    stage=$(mktemp -d .engines/stage.XXXXXXXX)
    trap 'rm -rf "$stage"' EXIT
    mkdir "$stage/bin"
    fetch() {
        local file="$1-llama-$release-bin-ubuntu-cuda-12.8-x64.tar.gz"
        curl -fsSL --retry 2 --proto '=https' "https://github.com/ggml-org/llama.cpp/releases/download/$release/${file#-}" -o "$stage/archive"
        echo "$2  $stage/archive" | sha256sum -c -
        tar xzf "$stage/archive" -C "$stage/bin" --strip-components=1
    }
    fetch '' "$engine"
    fetch cudart "$runtime"
    verify "$stage/bin"
    mv -T "$stage/bin" "$target"
else
    verify "$target"
fi
echo "LLAMA_CPP_PATH=$target/llama-server"
