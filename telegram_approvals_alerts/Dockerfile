# ==============================================================================
# Frappe Bench Compatible Container for telegram_approvals_alerts
# Allows mounting or installing the app inside a Frappe Bench environment
# ==============================================================================

FROM python:3.11-slim-bookworm

LABEL maintainer="Telegram Approvals Team"
LABEL description="Frappe/ERPNext Environment for telegram_approvals_alerts"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /workspace

# Install system utilities and build dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    git \
    build-essential \
    default-libmysqlclient-dev \
    pkg-config \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install Python requirements
RUN pip install --upgrade pip && \
    pip install requests pytest pytest-json-report "flit_core>=3.4,<4"

# Copy application source
COPY . /workspace/telegram_approvals_alerts

WORKDIR /workspace/telegram_approvals_alerts
ENV PYTHONPATH=/workspace/telegram_approvals_alerts

EXPOSE 8000

CMD ["pytest", "-v"]
