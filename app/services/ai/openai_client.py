"""
Cliente minimo da OpenAI Responses API, compartilhado pelos modulos de IA
(extracao de documentos e agente conversacional).

- Saida estruturada com JSON Schema estrito.
- Instrucoes do sistema separadas dos dados (campo `instructions`).
- Retentativa com espera curta para erros transitorios (429/5xx/timeout).
- Devolve o consumo de tokens para registro de custo.
"""

import json
import time
from dataclasses import dataclass, field

import httpx


RESPONSES_URL = "https://api.openai.com/v1/responses"
RETRYABLE_STATUS = {408, 409, 429, 500, 502, 503, 504}


class AIServiceError(Exception):
    """Falha ao consultar ou interpretar a resposta da IA."""


@dataclass
class AIResponse:
    data: dict | None
    output_text: str
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: list[dict] = field(default_factory=list)
    output_items: list[dict] = field(default_factory=list)
    response_id: str | None = None


def _parse(response_data: dict, expect_json: bool) -> AIResponse:
    if not isinstance(response_data, dict):
        raise AIServiceError("Resposta da API em formato inválido.")

    if response_data.get("status") not in ("completed", None):
        raise AIServiceError("A resposta da IA não foi concluída.")

    texts: list[str] = []
    tool_calls: list[dict] = []
    output = response_data.get("output") or []

    if not isinstance(output, list):
        raise AIServiceError("Estrutura de saída inválida.")

    for item in output:
        if not isinstance(item, dict):
            raise AIServiceError("Item de saída inválido.")
        if item.get("type") == "function_call":
            tool_calls.append(item)
            continue
        if item.get("type") != "message":
            continue
        for content in item.get("content") or []:
            if not isinstance(content, dict):
                raise AIServiceError("Conteúdo inválido.")
            if content.get("type") == "refusal":
                raise AIServiceError("A IA recusou a solicitação.")
            if content.get("type") == "output_text":
                text = content.get("text")
                if not isinstance(text, str):
                    raise AIServiceError("Texto inválido.")
                texts.append(text)

    usage = response_data.get("usage") or {}
    output_text = "".join(texts)

    data = None
    if expect_json and not tool_calls:
        try:
            data = json.loads(output_text)
        except (json.JSONDecodeError, TypeError):
            raise AIServiceError("A resposta da IA não contém JSON válido.")
        if not isinstance(data, dict):
            raise AIServiceError("A resposta da IA possui formato inválido.")

    return AIResponse(
        data=data,
        output_text=output_text,
        input_tokens=int(usage.get("input_tokens") or 0),
        output_tokens=int(usage.get("output_tokens") or 0),
        tool_calls=tool_calls,
        output_items=output,
        response_id=response_data.get("id"),
    )


def create_response(
    *,
    client: httpx.Client,
    api_key: str,
    model: str,
    instructions: str,
    input,
    schema: dict | None = None,
    schema_name: str = "result",
    tools: list[dict] | None = None,
    max_retries: int = 2,
    backoff_seconds: float = 1.0,
) -> AIResponse:
    if not api_key or not model:
        raise AIServiceError("Configuração da IA incompleta.")

    body: dict = {
        "model": model,
        "instructions": instructions,
        "input": input,
        # Nao guardar conversas com dados financeiros no provedor.
        "store": False,
    }

    if schema is not None:
        body["text"] = {
            "format": {
                "type": "json_schema",
                "name": schema_name,
                "strict": True,
                "schema": schema,
            }
        }

    if tools:
        body["tools"] = tools

    last_error: Exception | None = None

    for attempt in range(max_retries + 1):
        try:
            response = client.post(
                RESPONSES_URL,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=body,
            )
            if response.status_code in RETRYABLE_STATUS and attempt < max_retries:
                time.sleep(backoff_seconds * (2 ** attempt))
                continue
            response.raise_for_status()
            return _parse(response.json(), expect_json=schema is not None)

        except httpx.HTTPStatusError as error:
            raise AIServiceError(f"A API retornou erro HTTP {error.response.status_code}.")
        except httpx.TimeoutException as error:
            last_error = error
            if attempt < max_retries:
                time.sleep(backoff_seconds * (2 ** attempt))
                continue
        except httpx.HTTPError as error:
            last_error = error
            break
        except ValueError:
            raise AIServiceError("A API retornou uma resposta inválida.")

    raise AIServiceError(f"Não foi possível comunicar com a API ({type(last_error).__name__}).")
