FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

# Build the sample database into the image so the container starts ready to go.
RUN python -m querypilot.data.seed_db

EXPOSE 8000
# Pass your key at runtime: docker run -e ANTHROPIC_API_KEY=... -p 8000:8000 querypilot
CMD ["querypilot", "serve", "--host", "0.0.0.0", "--port", "8000"]
