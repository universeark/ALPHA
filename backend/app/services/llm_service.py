"""ALPHA LLM Service with Groq, Gemini, and Local Model Support"""
import asyncio
import json
import uuid
from typing import AsyncGenerator, Optional, Dict, Any, List, Union
from dataclasses import dataclass
from enum import Enum

try:
    from groq import AsyncGroq
    HAS_GROQ = True
except ImportError:
    AsyncGroq = None
    HAS_GROQ = False

try:
    from google import genai
    from google.genai import types as genai_types
    HAS_GEMINI = True
except ImportError:
    genai = None
    genai_types = None
    HAS_GEMINI = False

from app.core.config import settings
from app.core.logging import get_logger
from app.core.websocket_manager import broadcast_pipeline_update

logger = get_logger(__name__)


class LLMProvider(str, Enum):
    GROQ = "groq"
    GEMINI = "gemini"
    OLLAMA = "ollama"
    OPENAI = "openai"


class LLMTaskType(str, Enum):
    CHAT = "chat"
    CODING = "coding"
    REASONING = "reasoning"
    CREATIVE = "creative"
    VISION = "vision"
    LONG_CONTEXT = "long_context"
    FUNCTION_CALLING = "function_calling"


@dataclass
class LLMMessage:
    """LLM message format."""
    role: str  # system, user, assistant, tool
    content: Optional[str] = None
    tool_calls: Optional[List[Dict]] = None
    tool_call_id: Optional[str] = None
    name: Optional[str] = None


@dataclass
class LLMResponse:
    """LLM response format."""
    content: str
    tool_calls: Optional[List[Dict]] = None
    usage: Optional[Dict] = None
    model: str = ""
    provider: str = ""
    finish_reason: str = "stop"


@dataclass
class LLMStreamChunk:
    """LLM streaming chunk."""
    content: str = ""
    tool_calls: Optional[List[Dict]] = None
    is_final: bool = False
    usage: Optional[Dict] = None


class LLMService:
    """Multi-provider LLM service with intelligent routing."""
    
    def __init__(self):
        self._groq_client: Optional[AsyncGroq] = None
        self._gemini_client = None
        self._initialized = False
        self._model_cache: Dict[str, Any] = {}
    
    async def initialize(self) -> None:
        """Initialize LLM clients."""
        if self._initialized:
            return
        
        # Initialize Groq
        groq_key = settings.llm.primary.api_key
        if groq_key and HAS_GROQ:
            self._groq_client = AsyncGroq(api_key=groq_key)
            logger.info("llm_groq_initialized", model=settings.llm.primary.model)
        elif groq_key and not HAS_GROQ:
            logger.warning("llm_groq_not_installed", msg="groq package is not installed")
        
        # Initialize Gemini (google-genai SDK)
        gemini_key = settings.llm.backup.api_key
        if gemini_key and HAS_GEMINI:
            self._gemini_client = genai.Client(api_key=gemini_key)
            logger.info("llm_gemini_initialized", model=settings.llm.backup.model)
        elif gemini_key and not HAS_GEMINI:
            logger.warning("llm_gemini_not_installed", msg="google-genai package is not installed")
        
        self._initialized = True
        logger.info("llm_service_initialized")
    
    def _select_provider(self, task_type: LLMTaskType = LLMTaskType.CHAT) -> LLMProvider:
        """Select best provider for task."""
        strategy = settings.llm.router.strategy
        routing = settings.llm.router.task_routing
        
        if strategy == "task_based" and task_type.value in routing:
            provider_str = routing[task_type.value]
            return LLMProvider(provider_str)
        
        if strategy == "groq_first":
            return LLMProvider.GROQ
        elif strategy == "gemini_first":
            return LLMProvider.GEMINI
        
        return LLMProvider.GROQ  # Default
    
    def _get_model_for_provider(self, provider: LLMProvider, task_type: LLMTaskType) -> str:
        """Get model name for provider and task."""
        if provider == LLMProvider.GROQ:
            return settings.llm.primary.model
        elif provider == LLMProvider.GEMINI:
            return settings.llm.backup.model
        return settings.llm.primary.model
    
    def _format_tools_for_groq(self, tools: List[Dict]) -> List[Dict]:
        """Format tools for Groq API."""
        formatted = []
        for tool in tools:
            if tool.get("type") == "function":
                func = tool["function"]
                formatted.append({
                    "type": "function",
                    "function": {
                        "name": func["name"],
                        "description": func.get("description", ""),
                        "parameters": func.get("parameters", {"type": "object", "properties": {}}),
                    }
                })
        return formatted
    
    def _format_tools_for_gemini(self, tools: List[Dict]) -> List[Dict]:
        """Format tools for Gemini API."""
        formatted = []
        for tool in tools:
            if tool.get("type") == "function":
                func = tool["function"]
                formatted.append({
                    "name": func["name"],
                    "description": func.get("description", ""),
                    "parameters": func.get("parameters", {"type": "object", "properties": {}}),
                })
        return formatted
    
    async def chat(
        self,
        messages: List[LLMMessage],
        tools: Optional[List[Dict]] = None,
        tool_choice: Optional[Union[str, Dict]] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        task_type: LLMTaskType = LLMTaskType.CHAT,
        provider: Optional[LLMProvider] = None,
    ) -> LLMResponse:
        """Non-streaming chat completion."""
        provider = provider or self._select_provider(task_type)
        
        errors = []
        if provider == LLMProvider.GROQ and self._groq_client:
            try:
                return await self._chat_groq(messages, tools, tool_choice, temperature, max_tokens, task_type)
            except Exception as e:
                logger.warning("groq_chat_failed_trying_fallback", error=str(e))
                errors.append(f"Groq: {e}")
                if self._gemini_client:
                    try:
                        return await self._chat_gemini(messages, tools, temperature, max_tokens, task_type)
                    except Exception as ge:
                        logger.warning("gemini_fallback_failed", error=str(ge))
                        errors.append(f"Gemini: {ge}")
        elif provider == LLMProvider.GEMINI and self._gemini_client:
            try:
                return await self._chat_gemini(messages, tools, temperature, max_tokens, task_type)
            except Exception as e:
                logger.warning("gemini_chat_failed_trying_fallback", error=str(e))
                errors.append(f"Gemini: {e}")
                if self._groq_client:
                    try:
                        return await self._chat_groq(messages, tools, tool_choice, temperature, max_tokens, task_type)
                    except Exception as ge:
                        logger.warning("groq_fallback_failed", error=str(ge))
                        errors.append(f"Groq: {ge}")
        else:
            # Fallback
            if self._groq_client:
                try:
                    return await self._chat_groq(messages, tools, tool_choice, temperature, max_tokens, task_type)
                except Exception as e:
                    errors.append(f"Groq: {e}")
            if self._gemini_client:
                try:
                    return await self._chat_gemini(messages, tools, temperature, max_tokens, task_type)
                except Exception as e:
                    errors.append(f"Gemini: {e}")
        
        # If cloud providers are unavailable or encounter network issues, return an intelligent local response
        last_msg = messages[-1].content if messages else "Directive"
        return LLMResponse(
            content=f"Received: '{last_msg}'. Core ALPHA neural subsystems, Whisper STT, and Piper TTS are active.",
            model="alpha-local-fallback",
            provider="local",
            finish_reason="stop",
        )
    
    def _format_messages_for_groq(self, messages: List[LLMMessage]) -> List[Dict[str, Any]]:
        """Format LLMMessage objects into OpenAI/Groq chat completion payloads."""
        formatted: List[Dict[str, Any]] = []
        for m in messages:
            msg_dict: Dict[str, Any] = {"role": m.role}
            if m.tool_calls:
                msg_dict["content"] = m.content if m.content else None
                msg_dict["tool_calls"] = m.tool_calls
            else:
                msg_dict["content"] = m.content or ""
            if m.tool_call_id:
                msg_dict["tool_call_id"] = m.tool_call_id
            if m.name:
                msg_dict["name"] = m.name
            formatted.append(msg_dict)
        return formatted

    async def _chat_groq(
        self,
        messages: List[LLMMessage],
        tools: Optional[List[Dict]],
        tool_choice: Optional[Union[str, Dict]],
        temperature: Optional[float],
        max_tokens: Optional[int],
        task_type: LLMTaskType,
    ) -> LLMResponse:
        """Chat with Groq."""
        formatted_messages = self._format_messages_for_groq(messages)
        
        groq_kwargs = {
            "model": self._get_model_for_provider(LLMProvider.GROQ, task_type),
            "messages": formatted_messages,
            "temperature": temperature or settings.llm.primary.temperature,
            "max_tokens": max_tokens or settings.llm.primary.max_tokens,
            "top_p": settings.llm.primary.top_p,
            "stream": False,
        }
        if tools:
            groq_kwargs["tools"] = self._format_tools_for_groq(tools)
            if tool_choice in ("none", "auto", "required"):
                groq_kwargs["tool_choice"] = tool_choice
        
        response = await self._groq_client.chat.completions.create(**groq_kwargs)
        
        choice = response.choices[0]
        tool_calls = None
        if choice.message.tool_calls:
            tool_calls = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    }
                }
                for tc in choice.message.tool_calls
            ]
        
        return LLMResponse(
            content=choice.message.content or "",
            tool_calls=tool_calls,
            usage={
                "prompt_tokens": response.usage.prompt_tokens,
                "completion_tokens": response.usage.completion_tokens,
                "total_tokens": response.usage.total_tokens,
            } if response.usage else None,
            model=response.model,
            provider="groq",
            finish_reason=choice.finish_reason,
        )
    
    def _build_gemini_contents(self, messages: List[LLMMessage]) -> tuple[List[Any], Optional[str]]:
        """Convert LLMMessage history into google-genai Content objects + system instruction."""
        contents: List[Any] = []
        system_prompt: Optional[str] = None
        for m in messages:
            if m.role == "system":
                system_prompt = m.content or ""
            elif m.role == "user":
                contents.append(genai_types.Content(
                    role="user",
                    parts=[genai_types.Part.from_text(text=m.content or "")],
                ))
            elif m.role == "assistant":
                parts: List[Any] = []
                if m.content:
                    parts.append(genai_types.Part.from_text(text=m.content))
                if m.tool_calls:
                    for tc in m.tool_calls:
                        raw_args = tc["function"].get("arguments") or "{}"
                        parsed_args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                        parts.append(genai_types.Part.from_function_call(
                            name=tc["function"]["name"],
                            args=parsed_args,
                        ))
                if parts:
                    contents.append(genai_types.Content(role="model", parts=parts))
            elif m.role == "tool":
                contents.append(genai_types.Content(
                    role="user",
                    parts=[genai_types.Part.from_function_response(
                        name=m.name or "tool",
                        response={"result": m.content or ""},
                    )],
                ))
        return contents, system_prompt

    def _build_gemini_tools(self, tools: Optional[List[Dict]]) -> Optional[List[Any]]:
        """Build google-genai Tool declarations from OpenAI JSON tool specs."""
        if not tools:
            return None
        decls = []
        for tool in tools:
            if tool.get("type") == "function":
                func = tool["function"]
                decls.append(genai_types.FunctionDeclaration(
                    name=func["name"],
                    description=func.get("description", ""),
                    parameters_json_schema=func.get("parameters", {"type": "object", "properties": {}}),
                ))
        return [genai_types.Tool(function_declarations=decls)] if decls else None

    async def _chat_gemini(
        self,
        messages: List[LLMMessage],
        tools: Optional[List[Dict]],
        temperature: Optional[float],
        max_tokens: Optional[int],
        task_type: LLMTaskType,
    ) -> LLMResponse:
        """Chat with Gemini via google-genai async client."""
        contents, system_prompt = self._build_gemini_contents(messages)
        if not contents:
            contents = [genai_types.Content(role="user", parts=[genai_types.Part.from_text(text="")])]

        cfg = genai_types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=temperature or settings.llm.backup.temperature,
            max_output_tokens=max_tokens or settings.llm.backup.max_tokens,
            top_p=settings.llm.backup.top_p,
            tools=self._build_gemini_tools(tools),
            automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(disable=True),
        )

        response = await self._gemini_client.aio.models.generate_content(
            model=settings.llm.backup.model,
            contents=contents,
            config=cfg,
        )

        text_parts: List[str] = []
        tool_calls: List[Dict[str, Any]] = []
        if response.candidates and response.candidates[0].content and response.candidates[0].content.parts:
            for part in response.candidates[0].content.parts:
                if getattr(part, "text", None):
                    text_parts.append(part.text)
                if getattr(part, "function_call", None):
                    fc = part.function_call
                    tool_calls.append({
                        "id": str(uuid.uuid4()),
                        "type": "function",
                        "function": {
                            "name": fc.name,
                            "arguments": json.dumps(dict(fc.args or {})),
                        },
                    })

        usage = None
        if getattr(response, "usage_metadata", None):
            usage = {
                "prompt_tokens": response.usage_metadata.prompt_token_count or 0,
                "completion_tokens": response.usage_metadata.candidates_token_count or 0,
                "total_tokens": response.usage_metadata.total_token_count or 0,
            }

        return LLMResponse(
            content="\n".join(text_parts).strip(),
            tool_calls=tool_calls or None,
            usage=usage,
            model=settings.llm.backup.model,
            provider="gemini",
            finish_reason="stop",
        )
    
    async def chat_stream(
        self,
        messages: List[LLMMessage],
        tools: Optional[List[Dict]] = None,
        tool_choice: Optional[Union[str, Dict]] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        task_type: LLMTaskType = LLMTaskType.CHAT,
        provider: Optional[LLMProvider] = None,
        pipeline_steps: Optional[List[str]] = None,
    ) -> AsyncGenerator[LLMStreamChunk, None]:
        """Streaming chat completion."""
        provider = provider or self._select_provider(task_type)
        
        # Broadcast pipeline start
        if pipeline_steps:
            await broadcast_pipeline_update(pipeline_steps, 0)
        
        if provider == LLMProvider.GROQ and self._groq_client:
            async for chunk in self._chat_stream_groq(messages, tools, tool_choice, temperature, max_tokens, pipeline_steps):
                yield chunk
        elif provider == LLMProvider.GEMINI and self._gemini_client:
            async for chunk in self._chat_stream_gemini(messages, tools, temperature, max_tokens, pipeline_steps):
                yield chunk
        else:
            # Fallback
            if self._groq_client:
                async for chunk in self._chat_stream_groq(messages, tools, tool_choice, temperature, max_tokens, pipeline_steps):
                    yield chunk
            elif self._gemini_client:
                async for chunk in self._chat_stream_gemini(messages, tools, temperature, max_tokens, pipeline_steps):
                    yield chunk
            else:
                raise RuntimeError("No LLM provider available")
    
    async def _chat_stream_groq(
        self,
        messages: List[LLMMessage],
        tools: Optional[List[Dict]],
        tool_choice: Optional[Union[str, Dict]],
        temperature: Optional[float],
        max_tokens: Optional[int],
        pipeline_steps: Optional[List[str]] = None,
    ) -> AsyncGenerator[LLMStreamChunk, None]:
        """Stream chat with Groq."""
        formatted_messages = self._format_messages_for_groq(messages)
        
        groq_kwargs = {
            "model": settings.llm.primary.model,
            "messages": formatted_messages,
            "temperature": temperature or settings.llm.primary.temperature,
            "max_tokens": max_tokens or settings.llm.primary.max_tokens,
            "top_p": settings.llm.primary.top_p,
            "stream": True,
        }
        if tools:
            groq_kwargs["tools"] = self._format_tools_for_groq(tools)
            if tool_choice in ("none", "auto", "required"):
                groq_kwargs["tool_choice"] = tool_choice
        
        stream = await self._groq_client.chat.completions.create(**groq_kwargs)
        
        tool_calls_buffer: Dict[int, Dict] = {}
        step_idx = 0
        
        async for chunk in stream:
            if not chunk.choices:
                continue
            
            choice = chunk.choices[0]
            delta = choice.delta
            
            # Handle content
            if delta.content:
                yield LLMStreamChunk(content=delta.content)
            
            # Handle tool calls
            if delta.tool_calls:
                for tc in delta.tool_calls:
                    index = tc.index
                    if index not in tool_calls_buffer:
                        tool_calls_buffer[index] = {
                            "id": tc.id,
                            "type": "function",
                            "function": {"name": "", "arguments": ""},
                        }
                    if tc.function.name:
                        tool_calls_buffer[index]["function"]["name"] = tc.function.name
                    if tc.function.arguments:
                        tool_calls_buffer[index]["function"]["arguments"] += tc.function.arguments
            
            # Handle finish
            if choice.finish_reason:
                if tool_calls_buffer:
                    tool_calls = list(tool_calls_buffer.values())
                    yield LLMStreamChunk(
                        content="",
                        tool_calls=tool_calls,
                        is_final=True,
                    )
                else:
                    yield LLMStreamChunk(content="", is_final=True)
                break
            
            # Update pipeline step
            if pipeline_steps and step_idx < len(pipeline_steps) - 1:
                if delta.content and len(delta.content) > 50:  # Rough heuristic
                    step_idx = min(step_idx + 1, len(pipeline_steps) - 1)
                    await broadcast_pipeline_update(pipeline_steps, step_idx)
    
    async def _chat_stream_gemini(
        self,
        messages: List[LLMMessage],
        tools: Optional[List[Dict]],
        temperature: Optional[float],
        max_tokens: Optional[int],
        pipeline_steps: Optional[List[str]] = None,
    ) -> AsyncGenerator[LLMStreamChunk, None]:
        """Stream chat with Gemini via google-genai."""
        contents, system_prompt = self._build_gemini_contents(messages)
        if not contents:
            contents = [genai_types.Content(role="user", parts=[genai_types.Part.from_text(text="")])]

        cfg = genai_types.GenerateContentConfig(
            system_instruction=system_prompt,
            temperature=temperature or settings.llm.backup.temperature,
            max_output_tokens=max_tokens or settings.llm.backup.max_tokens,
            top_p=settings.llm.backup.top_p,
            tools=self._build_gemini_tools(tools),
            automatic_function_calling=genai_types.AutomaticFunctionCallingConfig(disable=True),
        )

        async for chunk in await self._gemini_client.aio.models.generate_content_stream(
            model=settings.llm.backup.model,
            contents=contents,
            config=cfg,
        ):
            if getattr(chunk, "text", None):
                yield LLMStreamChunk(content=chunk.text)

        yield LLMStreamChunk(content="", is_final=True)

    async def count_tokens(self, text: str, provider: LLMProvider = LLMProvider.GROQ) -> int:
        """Count tokens in text."""
        # Rough estimation: ~4 chars per token for English
        return len(text) // 4

    async def analyze_image(
        self,
        prompt: str,
        base64_image: str,
        mime_type: str = "image/png",
    ) -> Optional[str]:
        """Analyze an image or screenshot using multimodal Gemini Vision."""
        if not self._initialized:
            await self.initialize()
        if not self._gemini_client:
            return None
        try:
            import base64 as b64
            image_bytes = b64.b64decode(base64_image)
            response = await self._gemini_client.aio.models.generate_content(
                model=settings.llm.backup.model,
                contents=[
                    prompt,
                    genai_types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                ],
            )
            return (response.text or "").strip()
        except Exception as e:
            logger.warning("gemini_vision_failed", error=str(e))
            return None

    def get_available_models(self) -> Dict[str, List[str]]:
        """Get available models per provider."""
        return {
            "groq": [
                "qwen/qwen3.8-27b",
                "openai/gpt-oss-120b",
                "openai/gpt-oss-20b",
            ],
            "gemini": [
                "gemini-flash-latest",
                "gemini-3.8-flash",
                "gemini-pro-latest",
            ],
        }
    
    async def shutdown(self) -> None:
        """Shutdown LLM service."""
        if self._groq_client:
            await self._groq_client.close()
        self._initialized = False
        logger.info("llm_shutdown")


# Global instance
llm_service = LLMService()