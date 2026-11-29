"""Read Windows AC/DC settings, or explicitly apply/restore a recorded plan."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import UUID


SETTINGS = {"lid": ("SUB_BUTTONS", "LIDACTION"), "sleep": ("SUB_SLEEP", "STANDBYIDLE"),
            "hibernate": ("SUB_SLEEP", "HIBERNATEIDLE"), "display": ("SUB_VIDEO", "VIDEOIDLE")}
TARGET = {"lid":[0,0], "sleep":[0,0], "hibernate":[0,0], "display":[300,180]}


def power(*args):
    result = subprocess.run(["powercfg.exe", *args], capture_output=True)
    if result.returncode:
        raise RuntimeError(f"powercfg {args[0]} failed (exit {result.returncode}). Check plan support and permissions.")
    return result.stdout


def active():
    match = re.search(rb"[\da-fA-F]{8}-(?:[\da-fA-F]{4}-){3}[\da-fA-F]{12}", power("/getactivescheme"))
    if not match:
        raise RuntimeError("Cannot identify the active power scheme.")
    return str(UUID(match.group().decode("ascii")))


def read(scheme):
    result = {}
    for name,(group,setting) in SETTINGS.items():
        values = re.findall(rb"0x([\da-fA-F]+)", power("/qh",scheme,group,setting))[-2:]
        if len(values) != 2:
            raise RuntimeError(f"Cannot read both AC/DC values for {name}.")
        result[name] = [int(value,16) for value in values]
    return result


def validate(settings):
    if (not isinstance(settings,dict) or set(settings) != set(SETTINGS) or
            any(not isinstance(pair,list) or len(pair)!=2 or
                any(type(v) is not int or not 0<=v<=0xffffffff for v in pair) for pair in settings.values())):
        raise ValueError("Invalid AC/DC snapshot.")
    return settings


def change(scheme, before, target):
    if active()!=scheme:
        raise RuntimeError("The active scheme changed. Recheck it before continuing.")
    for name,(group,setting) in SETTINGS.items():
        for i,mode in enumerate(("ac","dc")):
            if before[name][i]!=target[name][i]:
                power("/set"+mode+"valueindex",scheme,group,setting,str(target[name][i]))
    if active()!=scheme:
        raise RuntimeError("Active scheme changed during setup.")
    power("/setactive",scheme)
    if read(scheme)!=target:
        raise RuntimeError("The values read from the plan differ from the requested values.")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=["show","apply","restore"], nargs="?", default="show")
    cli.add_argument("--backup", type=Path, help="A local backup file for this PC and active scheme.")
    args = cli.parse_args()
    if os.name!="nt":
        cli.error("Windows is required.")
    if args.action!="show" and not args.backup:
        cli.error("Select a --backup file for this computer.")
    scheme=active()
    before=read(scheme)
    computer=os.environ["COMPUTERNAME"]
    if args.action=="show":
        print(json.dumps({"scheme":scheme,"order":["AC","DC"],"settings":before},indent=2))
        return
    if args.action=="apply":
        with args.backup.open("x",encoding="utf-8") as file:
            json.dump({"schema":1,"computer":computer,"scheme":scheme,"settings":before},file,indent=2)
        target=TARGET
    else:
        saved=json.loads(args.backup.read_text(encoding="utf-8"))
        if saved.get("schema")!=1 or saved.get("computer")!=computer or saved.get("scheme")!=scheme:
            raise ValueError("Snapshot computer or power scheme does not match.")
        target=validate(saved.get("settings"))
    try:
        change(scheme,before,target)
    except BaseException:
        if active()==scheme:
            change(scheme,read(scheme),before)
        raise
    print(json.dumps({"scheme":scheme,"verified":read(scheme)},indent=2))


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,RuntimeError) as err:
        sys.exit(str(err))
