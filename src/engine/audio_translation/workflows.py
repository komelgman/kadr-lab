"""LangGraph owns stage ordering and bounded routes, never resident model lifetime.

Only routing counters enter graph state. Private job data and PCM stay in the
nonpersistent runtime context. There is deliberately no process-resume checkpointer.
"""

from dataclasses import dataclass
from functools import lru_cache
from typing import Callable, TypedDict
from langgraph.graph import StateGraph, START, END
from langgraph.runtime import Runtime
from langsmith import tracing_context
from engine.shared.instrumentation import observe
from engine.audio_translation.reasoning import graph_v5


class State(TypedDict, total=False):
    entry: str
    route: str


@dataclass
class Execution:
    job: dict
    check: Callable
    functions: dict
    selection: tuple | None = None
    participants: Callable | None = None


SCENE = ("recognition", "translation", "synthesis", "mix")


@lru_cache(maxsize=8)
def graph(name):
    names = {"scene": SCENE, "react_v5": graph_v5.NODES}[name]
    builder = StateGraph(State, context_schema=Execution)

    def node(node_name):
        def invoke(state, runtime: Runtime[Execution]):
            execution = runtime.context
            job = execution.job
            execution.check()
            stage = node_name if name == "scene" else "translation"
            ids = (
                list(execution.selection)
                if execution.selection is not None
                else execution.participants(node_name)
                if execution.participants
                else [r["utterance_id"] for r in job["view"].get("utterances", [])]
            )
            with observe(
                job,
                "graph.node." + node_name,
                stage,
                ids,
                node=node_name,
                parameters=dict(workflow=name, node=node_name),
            ) as capture:
                patch = execution.functions[node_name]() or {}
                execution.check()
                output_ids = patch.pop("_ids", None)
                capture.ids = (
                    ids
                    if execution.selection is not None or execution.participants
                    else output_ids
                    or [r["utterance_id"] for r in job["view"].get("utterances", [])]
                    or ids
                )
                capture.result = dict(node=node_name, route=patch.get("route", "next"))
                return patch

        return invoke

    for name_node in names:
        builder.add_node(name_node, node(name_node))
    if name == "react_v5":
        graph_v5.connect(builder, START, END)
    elif name == "scene":
        builder.add_conditional_edges(
            START,
            lambda state: "synthesis" if state["entry"] == "mix" else state["entry"],
            {n: n for n in names},
        )
        for n in ("recognition", "translation", "mix"):
            builder.add_edge(n, END)
        builder.add_conditional_edges(
            "synthesis",
            lambda state: "mix" if state["entry"] == "mix" else "done",
            {"mix": "mix", "done": END},
        )
    return builder.compile(name="kadr_" + name)


def execute(
    name, job, check, functions, entry=None, selection=None, participants=None, *, recursion_limit=18
):
    check()
    # Local recording permission never implies permission for external telemetry.
    with tracing_context(enabled=False):
        graph(name).invoke(
            dict(entry=entry or ""),
            context=Execution(job, check, functions, selection, participants),
            config=dict(recursion_limit=recursion_limit, max_concurrency=1, callbacks=[]),
        )
    check()


def run_stage(pipeline, job, stage, report, check, utterance_id=None):
    import time
    from engine.shared.measurements import state, processed, snapshot, ready

    state(job)
    began = time.monotonic()
    if stage not in SCENE:
        raise ValueError("Неизвестная стадия графа.")
    check()
    prepare = getattr(pipeline, "prepare_graph", None)
    if prepare:
        prepare(job, report, check, stage=stage)
    result = {}

    def work():
        args = (job, utterance_id, report, check) if stage == "synthesis" else (job, report, check)
        result.update(
            getattr(
                pipeline,
                "synthesize"
                if stage == "synthesis"
                else "recognize"
                if stage == "recognition"
                else "translate"
                if stage == "translation"
                else "mix",
            )(*args)
        )
        check()
        from engine.contracts import StageResult
        from pydantic import ValidationError

        try:
            StageResult.model_validate(result)
        except ValidationError:
            raise ValueError("Результат стадии не соответствует контракту.") from None
        return dict(_ids=[r["utterance_id"] for r in result.get("utterances", [])])

    functions = {n: work for n in SCENE}
    if stage == "mix":

        def synthesize_all():
            prepare_mix = getattr(pipeline, "prepare_mix", None)
            if prepare_mix:
                prepare_mix(job, report, check)

        functions["synthesis"] = synthesize_all
    try:
        execute("scene", job, check, functions, stage, (utterance_id,) if stage == "synthesis" else None)
    finally:
        processed(job, time.monotonic() - began)
    if stage == "mix":
        ready(job)
    if job["_measurements"]["calls"]:
        result["execution_stats"] = snapshot(job)
    return result


def topology():
    return {name: graph(name).get_graph().to_json() for name in ("scene", "react_v5")}


def configuration(profile):
    from importlib.metadata import version
    import hashlib, json
    from engine.contracts import ProfileRef

    v = ProfileRef.model_validate(profile).version
    from engine.audio_translation.reasoning import prompts, decisions, evaluator

    schema = [prompts.TRANSLATION_SCHEMA, prompts.EDIT_SCHEMA, decisions.LOCAL_SCHEMA, evaluator.BINARY]
    rules = json.dumps(
        [
            decisions.MODEL,
            prompts.HEADER,
            prompts.LOCAL_SYSTEM,
            prompts.LOCAL_QUESTION,
            prompts.CUT,
            prompts.CHECK,
            prompts.TRANSLATE,
            prompts.RECONCILE,
            evaluator.CRITERIA,
            evaluator.RETRY,
            graph_v5.NODES,
        ],
        sort_keys=True,
    )
    schema_hash = hashlib.sha256(json.dumps(schema, sort_keys=True).encode()).hexdigest()
    return dict(
        policy="react_v" + v,
        orchestration=dict(
            library="langgraph", version=version("langgraph"), checkpoint="none", external_tracing=False
        ),
        contracts=dict(library="pydantic", version=version("pydantic"), strict=True),
        participants=dict(enabled=True, selective=True, dialogue_memory=True, memory_rows=12),
        react=dict(
            enabled=True,
            version=v,
            evaluator_optimizer=dict(enabled=True,max_retries=1),
            schema_sha256=schema_hash,
            rules_sha256=hashlib.sha256(rules.encode()).hexdigest(),
            repeat_asr=False,
            adaptive_timing=True,
        ),
    )
