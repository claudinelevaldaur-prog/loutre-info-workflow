"""Worker entrypoint: discovers workflows and runs the worker loop."""

import asyncio

import mistralai.workflows as workflows


async def main() -> None:
    workflow_classes = workflows.discover_all_workflows_in_package("workflows")

    from mistralai.workflows.client import get_mistral_client
    from mistralai.workflows.core.auth import RunAs

    client = get_mistral_client(run_as=RunAs.DEPLOYMENT)

    candidates = []
    nested = getattr(client, "workflows", None)
    if nested is not None:
        candidates.append(nested)
    candidates.append(client)
    module_runner = getattr(workflows, "run_worker", None)
    if callable(module_runner):
        candidates.append(module_runner)

    for target in candidates:
        fn = getattr(target, "run_worker", None)
        if fn is None and callable(target) and not hasattr(target, "run_worker"):
            fn = target
        if fn is not None:
            await fn(workflow_classes)
            return

    raise RuntimeError("No run_worker implementation found on the workflows SDK.")


if __name__ == "__main__":
    asyncio.run(main())
