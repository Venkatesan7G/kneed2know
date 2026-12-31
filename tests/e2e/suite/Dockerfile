FROM python:3.12-slim
RUN pip install --no-cache-dir "pytest>=8,<10" "httpx<1" "pyjwt[crypto]>=2.9,<3" "aiosmtpd>=1.4.6,<2" "psycopg[binary]>=3.2,<4"
WORKDIR /suite
COPY *.py ./
RUN mkdir /out
CMD ["pytest", "-q", "-p", "no:cacheprovider", "--tb=short", "--junitxml=/out/junit.xml"]
