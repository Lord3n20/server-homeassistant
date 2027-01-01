# Own small mod (seedschutz/): hides the seed hash, random slime chunks, strongholds stay where they are.
# Its mixins only use primitive types, so the mixin library is enough to compile (no Minecraft jar needed).
FROM eclipse-temurin:25-jdk AS seedschutz
ADD --checksum=sha256:03f0065023bfc3045d71bfb99872451d9ad5a0800a5a0dac34ab8c7d5c134f5d \
 "https://maven.fabricmc.net/net/fabricmc/sponge-mixin/0.17.5%2Bmixin.0.8.7/sponge-mixin-0.17.5%2Bmixin.0.8.7.jar" /mixin.jar
COPY seedschutz /src
RUN javac -proc:none -cp /mixin.jar -d /src/res $(find /src/src -name '*.java') && jar --create --file /seedschutz.jar -C /src/res .

# Own small mod (claimtp/): /claimtp teleports to the own Flan claim for items. It uses Minecraft classes, so it
# is compiled against the server jar and the pinned versions of loader, fabric-api and Flan.
FROM eclipse-temurin:25-jdk AS claimtp
WORKDIR /cp
ADD "https://piston-data.mojang.com/v1/objects/33680f5f2ac32864d6d7cf5e56a705fdb3e05f4c/server.jar" /server.jar
ADD "https://maven.fabricmc.net/net/fabricmc/fabric-loader/0.20.1/fabric-loader-0.20.1.jar" loader.jar
ADD "https://cdn.modrinth.com/data/Si383TIH/versions/8PVcH9Li/flan-26.3-1.12.9-fabric.jar" flan.jar
ADD "https://cdn.modrinth.com/data/P7dR8mSH/versions/uim1dISX/fabric-api-0.170.0%2B26.3.jar" /fabric-api.jar
RUN printf '%s\n' "33680f5f2ac32864d6d7cf5e56a705fdb3e05f4c  /server.jar" | sha1sum -c - \
 && echo "d0c5a082e07410aaff9de7ab196aa6b4236002870f9ba3ad5c1260fcce5110ad  loader.jar" | sha256sum -c - \
 && printf '%s\n' "e3c28d585fa518f645670e4b920272eb0af582737b816213a6b42f82c06d8f42ada82b747a7fb1d62f7fe2c7207f327b555ba3828a0691c3d957d508c7d0df36  flan.jar" "a6788f663f7ab3744611952a1515d61373beb09d8db2f2646003c0260773da8300f6081eb8b67d485a2a7472b42093b85fb8fade63c4cd0284e24c755c49e854  /fabric-api.jar" | sha512sum -c - \
 && jar xf /server.jar META-INF/versions META-INF/libraries && jar xf /fabric-api.jar META-INF/jars
COPY claimtp /src
RUN javac -proc:none -d /src/res -cp "$(find /cp -name '*.jar' | tr '\n' ':')" $(find /src/src -name '*.java') \
 && jar --create --file /claimtp.jar -C /src/res .

# Own small mod (biomfix/): season changes and /fillbiome crashed the server because antixray expects a chunk
# packet whenever a paletted container is written. Uses Minecraft classes, built in the claimtp stage.
FROM claimtp AS biomfix
COPY --from=seedschutz /mixin.jar /cp/mixin.jar
COPY biomfix /biomfix
RUN javac -proc:none -d /biomfix/res -cp "$(find /cp -name '*.jar' | tr '\n' ':')" $(find /biomfix/src -name '*.java') \
 && jar --create --file /biomfix.jar -C /biomfix/res .

# Own small mod (tiere/): dogs that do not sit catch up with their owner (also on water), and dogs, allays and
# named mobs show on the web map. Compiled against Minecraft, Fabric API and Dynmap.
FROM claimtp AS tiere
ADD --checksum=sha256:42f86f49187860f46887ac7ddd4d52332633e158d8b13d559154ab69ca72383f \
 "https://github.com/webbukkit/dynmap/releases/download/ce-3.10.0/Dynmap-CE-3.10.0-fabric-26.1.jar" /cp/dynmap.jar
COPY tiere /tiere
RUN javac -proc:none -d /tiere/res -cp "$(find /cp -name '*.jar' | tr '\n' ':')" $(find /tiere/src -name '*.java') \
 && jar --create --file /tiere.jar -C /tiere/res .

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
COPY --from=claimtp /claimtp.jar /extra-mods/claimtp.jar
COPY --from=biomfix /biomfix.jar /extra-mods/biomfix.jar
COPY --from=tiere /tiere.jar /extra-mods/tiere.jar
# Web map Dynmap CE: no Modrinth build for 26.x, pinned jar from the GitHub release
ADD --chmod=644 --checksum=sha256:42f86f49187860f46887ac7ddd4d52332633e158d8b13d559154ab69ca72383f \
 "https://github.com/webbukkit/dynmap/releases/download/ce-3.10.0/Dynmap-CE-3.10.0-fabric-26.1.jar" /extra-mods/dynmap.jar
# Debug stick for survival players (stick + chorus fruit): pinned mod; blocks and properties in debugstick/SDS.json,
# only in own or trusted claims (claimtp/DebugStickGuard)
ADD --chmod=644 --checksum=sha256:3f085bc573a172ad963cad5148b6a08307d05300cca66ef5a62ac4eb9ee4912b \
 "https://cdn.modrinth.com/data/9rVMDWPD/versions/WIECNjRO/survival-debug-mod-1.2.4%2B26.4.1.jar" /extra-mods/sds.jar
COPY debugstick/SDS.json /SDS.json
COPY motd.conf /motd.conf
RUN chmod +x /run.sh
ENTRYPOINT [ "/run.sh" ]
