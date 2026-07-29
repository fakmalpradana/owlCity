import os

for name, value in {
    "STORAGE_ROOT": "/tmp/owlcity-test-storage",
    "DATABASE_URL": "postgresql+psycopg://owlcity_api:api-secret@db:5432/citydb",
    "REDIS_URL": "redis://redis:6379/0",
    "ALLOWED_ORIGINS": "http://localhost:3000",
    "OLLAMA_BASE_URL": "http://host.docker.internal:11434",
    "OLLAMA_MODEL": "qwen2.5:3b",
    "WORKER_HEARTBEAT_TTL_S": "30",
}.items():
    os.environ.setdefault(name, value)
