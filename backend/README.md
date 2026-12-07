# backend

## Overview
Intermediate blueprint grouping the FastAPI server (`backend/app`) and automation domain/pipeline/integrations (`backend/bot`).

## Subdirectories & Boundaries
- `app`: [./app/README.md](./app/README.md) - FastAPI ASGI entrypoint, HTTP endpoints, and background queue monitor (`main.py`)
- `bot`: [./bot/README.md](./bot/README.md) - Domain models, FLY credentials, config, integrations, pipeline, and business rules
