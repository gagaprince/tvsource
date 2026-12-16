#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

VERSION="${1:-v1}"
JAR_NAME="tvsource-pan-${VERSION}.jar"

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
ZXING_JAR="${ZXING_JAR:-$(find "$HOME/.gradle/caches/modules-2/files-2.1/com.google.zxing/core/3.5.4" -name 'core-3.5.4.jar' 2>/dev/null | head -1)}"

for file in "$ANDROID_JAR" "$D8" "$HOST_CLASSES" "$ZXING_JAR"; do
  if [[ ! -f "$file" ]]; then
    echo "缺少构建依赖：$file" >&2
    exit 1
  fi
done

CLASS_DIR="$(mktemp -d "${TMPDIR:-/tmp}/tvsource-classes.XXXXXX")"
DEX_DIR="$(mktemp -d "${TMPDIR:-/tmp}/tvsource-dex.XXXXXX")"

javac -source 8 -target 8 -encoding UTF-8 \
  -classpath "$ANDROID_JAR:$HOST_CLASSES:$ZXING_JAR" \
  -d "$CLASS_DIR" \
  $(find spider/src/main/java -name '*.java')

"$D8" --release --min-api 24 \
  --lib "$ANDROID_JAR" \
  --classpath "$HOST_CLASSES" \
  --output "$DEX_DIR" \
  $(find "$CLASS_DIR" -name '*.class') "$ZXING_JAR"

mkdir -p output/jar
jar cf "output/jar/$JAR_NAME" -C "$DEX_DIR" classes.dex
echo "已生成 output/jar/$JAR_NAME"
shasum -a 256 "output/jar/$JAR_NAME"
