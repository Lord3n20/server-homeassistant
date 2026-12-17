#!/usr/bin/env python3
"""Global Events has no config. Turn off the meteor: Ereignis.moeglich() returns false for METEOR
(case 0: "overworld ? true : false" -> "false"), so the timer never picks it; a list without
possible events already returns null. /globalevents start meteor still works for operators.
Usage: ohne_meteor.py in.jar out.jar"""
import sys, zipfile

KLASSE = "de/md22/globalevents/Ereignis.class"
ALT = bytes.fromhex("a6000704a7")  # if_acmpne +7; iconst_1; goto  (METEOR: only in the overworld)
NEU = bytes.fromhex("a6000703a7")  # if_acmpne +7; iconst_0; goto  (never)

ein, aus = sys.argv[1:3]
with zipfile.ZipFile(ein) as zi, zipfile.ZipFile(aus, "w", zipfile.ZIP_DEFLATED) as zo:
    for e in zi.infolist():
        d = zi.read(e)
        if e.filename == KLASSE:
            if d.count(ALT) != 1:
                sys.exit("ohne_meteor: Stelle in Ereignis.moeglich nicht eindeutig, Global Events geändert?")
            d = d.replace(ALT, NEU); print("ohne_meteor: METEOR abgeschaltet")
        zo.writestr(e, d)
