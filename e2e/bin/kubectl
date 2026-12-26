#!/usr/bin/env python3
"""Answers like kubectl and logs every call."""

import json
import os
import sys

arguments = sys.argv[1:]
with open(os.environ["FAKE_KUBECTL_LOG"], "a") as handle:
    handle.write(json.dumps(arguments) + "\n")


def item(kind, name, spec=None, status=None):
    return {"kind": kind, "metadata": {"name": name}, "spec": spec or {}, "status": status or {}}


web = {"replicas": 2, "template": {"spec": {"containers": [{"image": "web:1.2"}]}}}
waiting = {"ready": False, "restartCount": 7, "state": {"waiting": {"reason": "CrashLoopBackOff"}}}
if arguments[:2] == ["config", "get-contexts"]:
    print("dev\nprod-eks")
elif arguments[:2] == ["config", "current-context"]:
    print("prod-eks")
elif "namespaces" in arguments:
    print(json.dumps({"items": [item("Namespace", "default"), item("Namespace", "stage")]}))
elif "json" in arguments:
    items = [
        item("Deployment", "web", web, {"readyReplicas": 1}),
        item("Pod", "web-1", {}, {"phase": "Running", "containerStatuses": [waiting]}),
        item("Service", "web", {"type": "ClusterIP", "ports": [{"port": 80}]}),
    ]
    print(json.dumps({"items": items}))
elif "diff" in arguments:
    print("-  image: web:1.2\n+  image: web:1.3")
    raise SystemExit(1)
else:
    print("done: " + " ".join(arguments[3:]))
