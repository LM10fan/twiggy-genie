FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TWIGGY_DATABASE=/data/twiggy.sqlite3
WORKDIR /app
RUN groupadd --system twiggy && useradd --system --gid twiggy twiggy \
    && install -d -o twiggy -g twiggy /data
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY accounts.py api_models.py commerce.py confirmation.py dataset.py domain.py genie.py genie_intent.py genie_routes.py mcp_tools.py party.py party_routes.py search.py server.py service.py storage.py ./
COPY web ./web
COPY twiggy_genie_v1/restaurants.json twiggy_genie_v1/dishes.json ./twiggy_genie_v1/
USER twiggy
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]
CMD ["python", "-m", "uvicorn", "server:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
