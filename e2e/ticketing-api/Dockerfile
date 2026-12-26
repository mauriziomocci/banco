FROM python:3.13-slim
RUN pip install --no-cache-dir "django>=5" pytest
WORKDIR /app
COPY . .
CMD ["python", "manage.py", "runserver", "--noreload", "0.0.0.0:8000"]
