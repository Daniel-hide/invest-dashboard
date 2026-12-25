FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY __init__.py main.py database.py engine.py market_calendar.py providers.py security.py symbols.py ./app/
COPY index.html ./app/static/index.html
ENV DB_PATH=/data/invest.db
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "::", "--port", "8000"]
