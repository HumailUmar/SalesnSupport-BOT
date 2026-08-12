"""
Scheduled Tasks Celery Background Tasks

Handles execution of scheduled tasks and autonomous agent runs.
"""

import asyncio
import logging
import uuid

from celery import shared_task

from src.services.scheduler.task_executor import TaskExecutor

logger = logging.getLogger(__name__)


@shared_task(name="scheduler.execute_scheduled_task", bind=True, max_retries=3)
def execute_scheduled_task(
    self,
    task_id: str,
    approval_id: str | None = None,
    feedback_text: str | None = None,
):
    """
    Execute a scheduled task.

    Args:
        task_id: Task UUID string
        approval_id: Optional approval request ID for human-in-the-loop
        feedback_text: Optional feedback text from human reviewer

    Returns:
        dict: Execution result with status and details
    """

    async def _execute():
        try:
            task_uuid = uuid.UUID(task_id)

            # Initialize task executor
            task_executor = TaskExecutor()

            # Execute the task
            logger.info(f"Executing scheduled task: {task_id}")
            if approval_id:
                logger.info(f"Task {task_id} executed with approval: {approval_id}")
            if feedback_text:
                logger.info(f"Task {task_id} executed with feedback: {feedback_text[:100]}...")

            # Execute task via TaskExecutor
            result = await task_executor.execute_task(
                task_id=task_uuid,
                approval_id=uuid.UUID(approval_id) if approval_id else None,
                feedback=feedback_text,
            )

            logger.info(f"Task {task_id} executed successfully")

            return {
                "status": "success",
                "task_id": task_id,
                "execution_id": str(result.get("execution_id", "")) if isinstance(result, dict) else "",
                "message": "Task executed successfully",
            }

        except Exception as e:
            logger.error(f"Error executing scheduled task {task_id}: {e}", exc_info=True)
            # Retry on unexpected errors
            raise self.retry(exc=e, countdown=60)

    # Run async function
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    return loop.run_until_complete(_execute())
