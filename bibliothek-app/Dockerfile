# Python-Standardbibliothek plus Pillow (Cover zuschneiden/verkleinern, wenn Claude sie schickt).
FROM python:3.13-alpine

RUN pip install --no-cache-dir "pillow>=11,<13"

COPY bibliothek.py bibliothek_mcp.py platten.py panel.html platten.html /app/

EXPOSE 8099
CMD ["python3", "-u", "/app/bibliothek.py"]
