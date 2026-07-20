# Bagimliliksiz Python stdlib sunucusu. Herhangi bir PaaS'ta calisir.
FROM python:3.12-slim
WORKDIR /app
COPY server.py .
# PaaS $PORT env'ini verir; server.py bunu okur (varsayilan 8090).
ENV PORT=8080
EXPOSE 8080
CMD ["python", "server.py"]
