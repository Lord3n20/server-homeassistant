# Plain Python standard library, nothing to install.
FROM python:3.13-alpine

COPY bibliothek.py bibliothek_mcp.py platten.py panel.html platten.html /app/

EXPOSE 8099
CMD ["python3", "-u", "/app/bibliothek.py"]
