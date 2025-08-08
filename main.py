import pyodbc
import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from datetime import datetime, timezone
import os
import math

# --- Classe de Conexão com o Banco de Dados ---
# Esta classe de conexão é robusta e utiliza o padrão de gerenciador de contexto (`with`),
# o que garante que a conexão será fechada corretamente em qualquer cenário.
class SQLServerConnection:
    """
    Gerencia a conexão com um banco de dados SQL Server usando pyodbc.
    A implementação com o padrão de gerenciador de contexto (`with`) assegura
    o fechamento da conexão mesmo em caso de exceções.
    """
    def __init__(self, server, database, username, password):
        self.server = server
        self.database = database
        self.username = username
        self.password = password
        self.connection = None
        self.cursor = None

    def __enter__(self):
        """Abre a conexão ao entrar no bloco 'with'."""
        try:
            connection_string = f"""
                DRIVER={{ODBC Driver 17 for SQL Server}};
                SERVER={self.server};
                DATABASE={self.database};
                UID={self.username};
                PWD={self.password};
                Connection Timeout=30;
            """
            self.connection = pyodbc.connect(connection_string)
            self.cursor = self.connection.cursor()
            return self
        except pyodbc.Error as ex:
            raise HTTPException(status_code=500, detail=f"Erro ao abrir a conexão: {ex}")

    def __exit__(self, exc_type, exc_val, exc_tb):
        """
        Fecha a conexão ao sair do bloco 'with'.
        Corrigido: Garante que o cursor e a conexão sejam fechados corretamente.
        """
        if self.cursor:
            self.cursor.close()
        if self.connection:
            self.connection.close()

    def execute_query(self, query, params=None, fetch_one=False):
        """Executa uma consulta SQL e retorna os resultados, se houver."""
        try:
            if params:
                self.cursor.execute(query, params)
            else:
                self.cursor.execute(query)

            # Corrigido: Agora verifica se há uma descrição do cursor, que indica que
            # a consulta retornou resultados (como é o caso de stored procedures com SELECT)
            if self.cursor.description:
                columns = [column[0] for column in self.cursor.description]
                results = self.cursor.fetchone() if fetch_one else self.cursor.fetchall()
                if results is None:
                    return []  # Retorna lista vazia em vez de None
                
                # Formata os resultados como uma lista de dicionários para facilitar o uso
                if isinstance(results, list):
                    return [dict(zip(columns, row)) for row in results]
                else:
                    return [dict(zip(columns, results))]
            else:
                self.connection.commit()
                return True
        except pyodbc.Error as ex:
            self.connection.rollback()
            raise HTTPException(status_code=500, detail=f"Erro ao executar a consulta: {ex}")

    def get_by_id(self, table_name, record_id):
        """Recupera um registro pelo ID."""
        # Corrigido: Seleciona apenas as colunas necessárias para evitar o erro ODBC.
        query = f"SELECT id, lat, lng FROM {table_name} WHERE id = ?"
        return self.execute_query(query, (record_id,), fetch_one=True)

    def upsert_record(self, table_name, record_id, data):
        """
        Faz upsert (INSERT/UPDATE) em um registro.
        Refatorado para não utilizar o campo 'date'.
        """
        existing_record = self.get_by_id(table_name, record_id)

        if existing_record:
            # Se o registro existe, faz um UPDATE
            set_clause = ", ".join([f"{key} = ?" for key in data.keys() if key != 'id'])
            query = f"UPDATE {table_name} SET {set_clause} WHERE id = ?"
            params = [data[key] for key in data.keys() if key != 'id'] + [record_id]
            self.execute_query(query, tuple(params))
            return {"status": "updated", "id": record_id}
        else:
            # Se o registro não existe, faz um INSERT
            columns = ", ".join(data.keys())
            placeholders = ", ".join(["?"] * len(data))
            query = f"INSERT INTO {table_name} ({columns}) VALUES ({placeholders})"
            self.execute_query(query, tuple(data.values()))
            return {"status": "inserted", "id": record_id}

    def get_closest_events(self, lat: float, lng: float):
        """
        Chama a stored procedure dbo.usp_GetClosestEvents para buscar os 5 eventos mais próximos.
        A lógica de cálculo de distância e filtragem por data é executada no banco de dados.
        """
        # A nova query agora chama diretamente a stored procedure com os parâmetros de lat e lng.
        query = "EXEC dbo.usp_GetClosestEvents @reference_lat=?, @reference_lng=?"
        params = (lat, lng)
        return self.execute_query(query, params)


# --- Modelo Pydantic para validação ---
class LocationData(BaseModel):
    """
    Modelo de dados para validar a entrada de eventos de localização.
    """
    id: str
    lat: float
    lng: float

# --- Configuração do FastAPI ---
app = FastAPI(
    title="Serviço de Localização Comlurb",
    description="Uma API RESTful para gerenciar eventos de localização e encontrar os pontos mais próximos.",
    version="1.0.0"
)

# As credenciais são lidas de variáveis de ambiente, um padrão de segurança
# fundamental para qualquer ambiente de produção.
DB_SERVER = os.environ.get("DB_SERVER", "sql_des")
DB_DATABASE = os.environ.get("DB_DATABASE", "des_estagio")
DB_USERNAME = os.environ.get("DB_USERNAME", "user_all")
DB_PASSWORD = os.environ.get("DB_PASSWORD", "t1c0ml8r@")

# --- Endpoint: Olá, Mundo! ---
@app.get(
    "/",
    summary="Verifica o status da API",
    description="Endpoint de teste simples para verificar se o serviço está online e funcionando.",
)
async def read_root():
    """
    Retorna uma mensagem de boas-vindas para indicar que a API está operacional.
    """
    return {"message": "Olá, Mundo! Seu serviço FastAPI está funcionando!"}

@app.post(
    "/location-data",
    status_code=201,
    summary="Insere ou atualiza um evento de localização",
    description="""
        Recebe dados de localização e faz um 'upsert' (INSERT ou UPDATE) em um registro
        na tabela 'eventos'. O 'id' do evento é usado como chave para determinar
        se um registro existente deve ser atualizado ou se um novo deve ser criado.
    """,
)
async def upsert_location_data(data: LocationData):
    """
    Endpoint para criar ou atualizar um registro de localização.
    O campo 'date' foi removido.
    """
    table_name = "eventos"  # Substitua pelo nome da sua tabela
    data_dict = data.model_dump()

    try:
        with SQLServerConnection(DB_SERVER, DB_DATABASE, DB_USERNAME, DB_PASSWORD) as db_conn:
            result = db_conn.upsert_record(table_name, data.id, data_dict)
            return result
    except HTTPException as e:
        raise e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro interno do servidor: {e}")

@app.get(
    "/closest-events",
    summary="Busca os 5 eventos mais próximos",
    description="""
        Retorna uma lista dos 5 eventos mais próximos de um ponto geográfico,
        com base na latitude e longitude fornecidas nos parâmetros de consulta.
        
        A distância e a filtragem são realizadas pelo banco de dados através de uma
        stored procedure.
        
        Parâmetros de consulta:
        - lat (float): A latitude do ponto de origem.
        - lng (float): A longitude do ponto de origem.
    """,
)
async def get_closest_events_endpoint(lat: float, lng: float):
    """
    Endpoint para buscar os 5 eventos mais próximos com base em uma latitude e longitude.
    """
    try:
        with SQLServerConnection(DB_SERVER, DB_DATABASE, DB_USERNAME, DB_PASSWORD) as db_conn:
            events = db_conn.get_closest_events(lat=lat, lng=lng)
            # A verificação foi alterada para simplesmente retornar a lista,
            # que será vazia se nenhum evento for encontrado.
            return events
    except HTTPException as e:
        raise e
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erro interno do servidor: {e}")


# --- Bloco de execução direta (para desenvolvimento) ---
# Este bloco só será executado se o script for rodado diretamente (ex: python main.py)
# Em ambiente de produção, Gunicorn/Uvicorn gerenciam a execução.
if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=6000, reload=True)
