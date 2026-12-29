"""A pretend language model that plays back prepared answers, so tests need no key."""

from itertools import count

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult

_numbers = count()


def call(name: str, **arguments) -> dict:
    return {"name": name, "args": arguments, "id": f"call-{next(_numbers)}"}


def says(*calls: dict, text: str = "") -> AIMessage:
    usage = {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110}
    return AIMessage(text, tool_calls=list(calls), usage_metadata=usage)


class ScriptedModel(BaseChatModel):
    answers: list
    offered: list = []  # which tools the model could choose from, per request
    seen: list = []  # what the model was shown, per request

    def bind_tools(self, tools, **kwargs):
        names = [t["function"]["name"] if isinstance(t, dict) else t.__name__ for t in tools]
        return self.bind(names=names)

    def _generate(self, messages, stop=None, run_manager=None, names=None, **kwargs):
        self.offered.append(names)
        self.seen.append(messages)
        answer = self.answers.pop(0) if self.answers else AIMessage("I have no more ideas.")
        if isinstance(answer, Exception):
            raise answer
        return ChatResult(generations=[ChatGeneration(message=answer)])

    @property
    def _llm_type(self) -> str:
        return "scripted"
