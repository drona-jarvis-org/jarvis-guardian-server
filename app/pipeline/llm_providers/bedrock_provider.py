"""AWS Bedrock chat provider (via langchain_aws.ChatBedrockConverse).

granted_by_role=true: no keys passed at all — boto3's default credential
chain resolves the host's attached IAM role (EC2/ECS/EKS). granted_by_role
=false: explicit access_key/secret_key/session_token from .env are used.
"""
from __future__ import annotations

from app.core.config import LLMProviderConfig, Secrets
from app.pipeline.llm_providers.base import LLMResult


def chat(cfg: LLMProviderConfig, secrets: Secrets, system: str | None, user: str, temperature: float) -> LLMResult:
    try:
        import boto3
        from langchain_aws import ChatBedrockConverse
    except ImportError as exc:
        return LLMResult("", False, f"bedrock deps not installed: {exc}")

    try:
        if cfg.granted_by_role:
            client = boto3.client("bedrock-runtime", region_name=cfg.region)
        else:
            client = boto3.client(
                "bedrock-runtime", region_name=cfg.region,
                aws_access_key_id=secrets.aws_access_key_id or None,
                aws_secret_access_key=secrets.aws_secret_access_key or None,
                aws_session_token=secrets.aws_session_token or None,
            )
        llm = ChatBedrockConverse(client=client, model=cfg.model, temperature=temperature)
        messages = []
        if system and system.strip():
            messages.append(("system", system))
        messages.append(("user", user))
        resp = llm.invoke(messages)
        return LLMResult(str(resp.content).strip(), True)
    except Exception as exc:
        return LLMResult("", False, str(exc))
