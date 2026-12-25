# Own small mod (seedschutz/): hides the seed hash, random slime chunks, strongholds stay where they are.
# Its mixins only use primitive types, so the mixin library is enough to compile (no Minecraft jar needed).
FROM eclipse-temurin:25-jdk AS seedschutz
RUN curl -fsSL -o /mixin.jar "https://maven.fabricmc.net/net/fabricmc/sponge-mixin/0.17.5%2Bmixin.0.8.7/sponge-mixin-0.17.5%2Bmixin.0.8.7.jar" \
 && echo "03f0065023bfc3045d71bfb99872451d9ad5a0800a5a0dac34ab8c7d5c134f5d  /mixin.jar" | sha256sum -c -
COPY seedschutz /src
RUN javac -proc:none -cp /mixin.jar -d /src/res $(find /src/src -name '*.java') && jar --create --file /seedschutz.jar -C /src/res .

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
COPY --from=seedschutz /seedschutz.jar /extra-mods/seedschutz.jar
RUN chmod +x /run.sh
ENTRYPOINT [ "/run.sh" ]
