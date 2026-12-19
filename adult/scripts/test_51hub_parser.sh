#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
JDK21_HOME="$(/usr/libexec/java_home -v 21 2>/dev/null || true)"
if [[ -z "$JDK21_HOME" ]]; then
  echo "需要 JDK 21" >&2
  exit 1
fi
JSON_JAR="${JSON_JAR:-$(find "$HOME/.gradle/caches/modules-2/files-2.1/org.json/json/20160810" -name 'json-20160810.jar' -print -quit)}"
if [[ ! -f "$JSON_JAR" ]]; then
  echo "缺少 org.json 测试依赖，可通过 JSON_JAR 指定" >&2
  exit 1
fi

CLASS_DIR="$(mktemp -d "${TMPDIR:-/tmp}/hub51-test-classes.XXXXXX")"
trap 'rm -rf "$CLASS_DIR"' EXIT

find "$ROOT/adult/spider/src/main/java/com/tvsource" -name '*.java' -print0 |
  xargs -0 "$JDK21_HOME/bin/javac" -source 8 -target 8 -encoding UTF-8 \
    -cp "$JSON_JAR" -d "$CLASS_DIR"
"$JDK21_HOME/bin/javac" -source 8 -target 8 -encoding UTF-8 \
  -cp "$CLASS_DIR:$JSON_JAR" -d "$CLASS_DIR" \
  $(find "$ROOT/adult/spider/src/test/java/com/tvsource" -name '*ParserTest.java')
"$JDK21_HOME/bin/java" -cp "$CLASS_DIR:$JSON_JAR" \
  com.tvsource.beer.BeerParserTest
"$JDK21_HOME/bin/java" -cp "$CLASS_DIR:$JSON_JAR" \
  com.tvsource.hub51.Hub51ParserTest "$@"
