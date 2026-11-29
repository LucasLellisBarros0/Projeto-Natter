"""Testa a conexao com o PostgreSQL local via SQLAlchemy. Nunca imprime a senha."""
import os

from dotenv import load_dotenv
from sqlalchemy import create_engine, text

load_dotenv()
engine = create_engine(os.environ["PG_URL"], connect_args={"connect_timeout": 10})
print("host:", engine.url.host, "| porta:", engine.url.port, "| banco:", engine.url.database)

with engine.connect() as conn:
    print("SELECT 1 ->", conn.execute(text("SELECT 1")).scalar_one())
    print("usuario/banco ->", conn.execute(text("SELECT current_user, current_database()")).one())
    print("versao ->", conn.execute(text("SELECT version()")).scalar_one())
