# Imagem oficial do Airflow (a mesma da Aula 08) + as bibliotecas de ML da PoC.
# O codigo NAO e copiado: monta-se por volume (docker-compose.yml).
FROM apache/airflow:3.3.2-python3.12
COPY requirements.txt /tmp/requirements-aula09.txt
RUN grep -viE '^(streamlit|altair|pytest|#)' /tmp/requirements-aula09.txt > /tmp/req-airflow.txt && pip install --no-cache-dir -r /tmp/req-airflow.txt
