#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
VERSION="${1:-v1}"
JAR_NAME="tvsource-51hub-${VERSION}.jar"

ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
JDK21_HOME="$(/usr/libexec/java_home -v 21 2>/dev/null || true)"
if [[ -n "$JDK21_HOME" ]]; then
  JAVA_HOME="$JDK21_HOME"
fi
export JAVA_HOME
export PATH="$JAVA_HOME/bin:$PATH"

ANDROID_JAR="${ANDROID_JAR:-$ANDROID_HOME/platforms/android-35/android.jar}"
D8="${D8:-$ANDROID_HOME/build-tools/35.0.1/d8}"
HOST_CLASSES="${HOST_CLASSES:-$ROOT/../webhtv/catvod/build/intermediates/compile_library_classes_jar/debug/bundleLibCompileToJarDebug/classes.jar}"

for file in "$ANDROID_JAR" "$D8" "$HOST_CLASSES"; do
  if [[ ! -f "$file" ]]; then
    printf '缺少构建依赖：%s\n' "$file" >&2
    exit 1
  fi
done

CLASS_DIR="$(mktemp -d "${TMPDIR:-/tmp}/tvsource-51hub-classes.XXXXXX")"
DEX_DIR="$(mktemp -d "${TMPDIR:-/tmp}/tvsource-51hub-dex.XXXXXX")"
trap 'rm -rf "$CLASS_DIR" "$DEX_DIR"' EXIT

find "$ROOT/adult/spider/src/main/java" -name '*.java' -print0 |
  xargs -0 javac -source 8 -target 8 -encoding UTF-8 \
    -classpath "$ANDROID_JAR:$HOST_CLASSES" \
    -d "$CLASS_DIR"

"$D8" --release --min-api 24 \
  --lib "$ANDROID_JAR" \
  --classpath "$HOST_CLASSES" \
  --output "$DEX_DIR" \
  $(find "$CLASS_DIR" -name '*.class')

mkdir -p "$ROOT/adult/output/jar"
jar cf "$ROOT/adult/output/jar/$JAR_NAME" -C "$DEX_DIR" classes.dex
printf '已生成 adult/output/jar/%s\n' "$JAR_NAME"
shasum -a 256 "$ROOT/adult/output/jar/$JAR_NAME"
