FROM itzg/minecraft-server:java25

COPY run.sh /run.sh
COPY konsole.py /konsole.py
COPY spawnschutz.py /spawnschutz.py
RUN chmod +x /run.sh
ENTRYPOINT [ "/run.sh" ]
