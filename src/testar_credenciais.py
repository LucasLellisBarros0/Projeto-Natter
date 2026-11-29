"""Testa as credenciais AWS e descobre a regiao do bucket (Fase 0).

Escreve um arquivo minimo dentro do prefixo individual. Nunca imprime segredos.
"""
import os

import boto3
from botocore.exceptions import ClientError
from dotenv import load_dotenv

load_dotenv()
BUCKET = os.environ["S3_BUCKET"]
PREFIXO = os.environ["S3_PREFIX"]
if not PREFIXO.endswith("_comex/"):
    raise SystemExit("S3_PREFIX deve ter o formato <primeironome>_comex/")

s3 = boto3.client("s3")


def tentar(rotulo, funcao):
    try:
        print(f"{rotulo}: OK {funcao() or ''}")
    except ClientError as e:
        cab = e.response["ResponseMetadata"].get("HTTPHeaders", {})
        print(f"{rotulo}: {e.response['Error']['Code']} "
              f"(regiao informada: {cab.get('x-amz-bucket-region')})")


chave = f"{PREFIXO}_teste_conexao.txt"
tentar("head_bucket (regiao)", lambda: s3.head_bucket(Bucket=BUCKET)
       ["ResponseMetadata"]["HTTPHeaders"].get("x-amz-bucket-region"))
tentar("put_object", lambda: s3.put_object(Bucket=BUCKET, Key=chave, Body=b"ok") and None)
tentar("head_object", lambda: s3.head_object(Bucket=BUCKET, Key=chave)["ContentLength"])
tentar("get_object", lambda: s3.get_object(Bucket=BUCKET, Key=chave)["Body"].read())
tentar("list (so no prefixo)", lambda: s3.list_objects_v2(
    Bucket=BUCKET, Prefix=PREFIXO)["KeyCount"])
tentar("head_object de chave inexistente", lambda: s3.head_object(
    Bucket=BUCKET, Key=f"{PREFIXO}_nao_existe.txt") and None)
