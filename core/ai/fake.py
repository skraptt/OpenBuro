"""A provider for tests: answers from a Python function, records every call, never networks."""

from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import BaseModel

from core.ai.base import ChatMessage, ChatTurn, StructuredResult, T, ToolSpec


@dataclass
class FakeCall:
    system: str
    user: str
    schema: type[BaseModel]


@dataclass
class FakeProvider:
    # Returns the structured output (an instance of ``schema``) or raises an AIError.
    respond: Callable[[str, str, type[BaseModel]], BaseModel]
    name: str = "fake"
    model: str = "fake-model"
    external: bool = False
    calls: list[FakeCall] = field(default_factory=list)
    # For chat(): returns the model's next turn (text and/or tool calls) or raises.
    chat_respond: Callable[[str, list[ChatMessage], list[ToolSpec]], ChatTurn] | None = None
    chat_calls: list[tuple[str, list[ChatMessage], list[ToolSpec]]] = field(default_factory=list)

    def structured(
        self, *, system: str, user: str, schema: type[T], max_tokens: int = 4096
    ) -> StructuredResult[T]:
        self.calls.append(FakeCall(system, user, schema))
        output = self.respond(system, user, schema)
        if not isinstance(output, schema):
            raise TypeError(f"fake responder returned {type(output).__name__}, not {schema}")
        return StructuredResult(
            output=output, provider=self.name, model=self.model, input_tokens=10, output_tokens=5
        )

    def chat(
        self,
        *,
        system: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec],
        max_tokens: int = 8192,
    ) -> ChatTurn:
        if self.chat_respond is None:
            raise TypeError("this fake provider has no chat_respond")
        self.chat_calls.append((system, list(messages), list(tools)))
        return self.chat_respond(system, messages, tools)
