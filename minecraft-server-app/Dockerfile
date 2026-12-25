FROM itzg/minecraft-server:java25

COPY run.sh /run.sh
COPY konsole.py /konsole.py
COPY spawnschutz.py /spawnschutz.py
COPY regeln.py /regeln.py
COPY karte.py /karte.py
# Global Events without the meteor (the mod has no config): fixed version, checksum, patched once at build time
COPY ohne_meteor.py /ohne_meteor.py
RUN curl -fsSL -o /tmp/ge.jar "https://cdn.modrinth.com/data/uFf18RCp/versions/APVIeXZ0/global-events-2.0.0%2Bmc26.3.jar" \
 && echo "c0530cb5924ec823821c91021d7fe0f124c4b230e04213f4a3d899b21425bb9668eb9183701fae85880a0787c883cca03b57b2f44830322bc67e79cffd4928c3  /tmp/ge.jar" | sha512sum -c - \
 && mkdir -p /extra-mods && python3 /ohne_meteor.py /tmp/ge.jar /extra-mods/global-events-ohne-meteor.jar && rm /tmp/ge.jar
RUN chmod +x /run.sh
ENTRYPOINT [ "/run.sh" ]
