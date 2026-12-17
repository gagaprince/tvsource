# -*- coding: utf-8 -*-

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build


def main():
    parser = argparse.ArgumentParser(description="Validate generated adult TVBox config")
    parser.add_argument("file")
    parser.add_argument("--local-relay", action="store_true")
    args = parser.parse_args()
    with open(args.file, encoding="utf-8") as handle:
        document = json.load(handle)
    build.validate_document(document, allow_http=args.local_relay)
    print("valid: %s sites, isolated adult config" % len(document["sites"]))


if __name__ == "__main__":
    main()
