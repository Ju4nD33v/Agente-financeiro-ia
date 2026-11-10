from fastapi import FastAPI

app = FastAPI(
    title="Agente de Conciliacao de IA",
    description="API para automacao de conciliacao bancaria",
    version="0.1.0"
)

@app.get("/health")
def verificar_sistema():
    return {
        "status": "ok",
        "mensagem": "API funcionando corretamente"
    }