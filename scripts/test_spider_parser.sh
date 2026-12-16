#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

JDK21_HOME="$(/usr/libexec/java_home -v 21 2>/dev/null || true)"
if [[ -n "$JDK21_HOME" ]]; then
  export JAVA_HOME="$JDK21_HOME"
fi
export PATH="$JAVA_HOME/bin:$PATH"

ANDROID_HOME="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
ANDROID_JAR="${ANDROID_JAR:-$ANDROID_HOME/platforms/android-35/android.jar}"
if [[ ! -f "$ANDROID_JAR" ]]; then
  echo "缺少 Android SDK：$ANDROID_JAR" >&2
  exit 1
fi

CLASS_DIR="$(mktemp -d "${TMPDIR:-/tmp}/tvsource-test-classes.XXXXXX")"
trap 'rm -rf "$CLASS_DIR"' EXIT

javac --release 8 -encoding UTF-8 -classpath "$ANDROID_JAR" -d "$CLASS_DIR" \
  spider/src/main/java/com/tvsource/pan/CookieStore.java \
  spider/src/main/java/com/tvsource/pan/Http.java \
  spider/src/main/java/com/tvsource/pan/QuarkException.java \
  spider/src/main/java/com/tvsource/pan/WoggClient.java \
  spider/src/test/java/com/tvsource/pan/WoggClientTest.java

java -cp "$CLASS_DIR:$ANDROID_JAR" com.tvsource.pan.WoggClientTest "$@"
