FROM repo.vsk.ru:5018/rtdm/vsk_product_assistant:base-v1.2

# libpq-dev + gcc — для psycopg2
RUN apt-get update && apt-get install -y \
    libpq-dev \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
COPY pip.conf /etc/pip.conf
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

