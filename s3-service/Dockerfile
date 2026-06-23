# =============================================================================
# 通用 Python 服务 Dockerfile
# 适用于 s3-service / kg-service / report-service / feedback-service
# =============================================================================
FROM python:3.10-slim

# 设置工作目录
WORKDIR /app

# 设置环境变量
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV PIP_NO_CACHE_DIR=1

# 安装系统依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

# 复制依赖文件并安装
COPY pyproject.toml ./
RUN pip install --upgrade pip && pip install .

# 复制源代码
COPY src/ ./src/

# 暴露端口（由具体服务覆盖）
ARG SERVICE_PORT=8000
ENV SERVICE_PORT=${SERVICE_PORT}
EXPOSE ${SERVICE_PORT}

# 启动命令（由具体服务覆盖）
CMD ["python", "-m", "uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "${SERVICE_PORT}"]
