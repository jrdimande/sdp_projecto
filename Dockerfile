FROM python:3.12-slim
WORKDIR /app
COPY app/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app /app
RUN mkdir -p /data
ENV PYTHONPATH=/app
EXPOSE 8001
CMD ["python","-m","uvicorn","main:app","--host","0.0.0.0","--port","8001"]
