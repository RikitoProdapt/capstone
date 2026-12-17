# ADR 0010: The copilot's LLM is OpenAI's GPT, called directly with an API key

## Context
The copilot is a single agent that chooses among tools and answers with evidence (ADR 0006). What the LLM needs is tool calling,
writing citations as instructed, and responses within 8 seconds (P95). Only masked text is passed to the LLM, and it is checked on the server side before being sent.
It is called from both the Azure VM acting as production (the region) and the cloud environment used for development. In the development environment, the key is kept in the environment's network secrets and attached at the network layer.

## Options
1. Call Claude through Anthropic's API (the initial implementation).
2. Call GPT through Azure OpenAI. The VM can call it with a managed identity, so no key needs to be stored. Processing can be confined within India's Data Zone.
3. Call GPT through OpenAI's API directly with an API key.

## Decision
We adopt option 3. The calls use the Responses API. The candidate models are `gpt-6.1-sol` (default), `gpt-6.1-terra`, and `gpt-6-luna`,
and the choice is made by comparing them in the AI quality evaluation (correctness, citation faithfulness, time, cost). The model can be changed in configuration (per agent since 2026-12-16; ADR 0013).

## Rationale
- With 2, as of 2026-12-14 this subscription's GPT-6 family quota was 0 in every region, so we would have had to wait for a quota request to be approved.
  the region has no GPT-6 family deployments at all. 3 lets us use the candidate models right away, with no request.
- With Chat Completions, this model cannot be given tools and reasoning depth at the same time. The Responses API supports both.
- No conversation is stored on the OpenAI side (`store=False`). To continue reasoning across tool calls, we receive the encrypted reasoning trace and send it back in the next request.
  The conversation format between the copilot core and the LLM interface does not depend on any particular LLM (`copilot/llm.py`). When switching LLMs,
  only the conversion inside this interface needs to change.

## Trade-offs
- Processing cannot be confined to India. Because only masked text is passed to the LLM, plaintext subscriber data does not leave,
  but the text does leave the operator's Azure. In production, we will move to 2 (Data Zone deployment).
- There is one more secret: the API key. The key is stored in Azure Key Vault, and `api` on the VM reads it at startup using the VM's managed identity
  (`deploy/azure/README.md`). It is not stored on disk or in the repository. Rotation is done by an administrator in the portal, after which `api` is recreated.
  In production, the LLM will be called directly with the managed identity of option 2, eliminating the key itself.
- Prices were entered from a third-party compilation (2026-11). They have not yet been checked against OpenAI's pricing page.
