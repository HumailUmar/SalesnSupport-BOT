"""
Task executor for running scheduled tasks
"""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from src.models_mongo.database_connection import DatabaseConnection, DatabaseConnectionType
from src.models_mongo.scheduled_task import ScheduledTask, TaskExecution, TaskNotification, TaskStatus
from src.services.database import ElasticsearchConnector, PostgreSQLConnector
from src.tasks.notification_tasks import send_task_notification

logger = logging.getLogger(__name__)


def _run_query_sync(db_connection: DatabaseConnection, query: str, task_id: Any) -> dict[str, Any]:
    """Run a database query synchronously (called via run_in_executor from async context)."""
    if db_connection.database_type == DatabaseConnectionType.POSTGRESQL:
        connector = PostgreSQLConnector(db_connection)
    elif db_connection.database_type == DatabaseConnectionType.ELASTICSEARCH:
        connector = ElasticsearchConnector(db_connection)
    else:
        raise ValueError(f"Unsupported database type: {db_connection.database_type}")

    async def _run():
        await connector.connect()
        try:
            results = await connector.execute_query(query)
            logger.info(f"Query executed successfully for task {task_id}")
            return {"success": True, "data": results, "row_count": len(results) if isinstance(results, list) else 0}
        except Exception as e:
            logger.error(f"Error executing query for task {task_id}: {str(e)}", exc_info=True)
            return {"success": False, "error": str(e), "data": None, "row_count": 0}
        finally:
            await connector.disconnect()

    return asyncio.run(_run())


class TaskExecutor:
    """Executes scheduled tasks"""

    def __init__(self):
        pass

    async def execute_task(self, task_id: str) -> dict[str, Any]:
        """
        Execute a scheduled task

        Args:
            task_id: ID of the task to execute

        Returns:
            Dict containing execution results
        """
        try:
            # Get the task
            task = await ScheduledTask.get(str(task_id))

            if not task:
                raise ValueError(f"Task {task_id} not found")

            if not task.is_active:
                logger.info(f"Task {task_id} is not active, skipping execution")
                return {"status": "skipped", "reason": "Task is not active"}

            # Create execution record
            execution = TaskExecution(task_id=str(task.id), status=TaskStatus.RUNNING, started_at=datetime.now(UTC))
            await execution.insert()

            has_notifications = (
                await TaskNotification.find_one(TaskNotification.task_id == str(task.id)) is not None
            )

            try:
                # Execute based on task type
                if task.task_type == "database_query":
                    task_result = await self._execute_database_query(task, execution)
                elif task.task_type == "chart_generation":
                    task_result = await self._execute_chart_generation(task, execution)
                else:
                    raise ValueError(f"Unknown task type: {task.task_type}")

                # Update execution record
                execution.status = TaskStatus.SUCCESS
                execution.completed_at = datetime.now(UTC)
                execution.result = task_result
                await execution.save()

                # Update task last run
                task.last_run_at = datetime.now(UTC)
                await task.save()

                # Send notifications if configured
                if has_notifications:
                    send_task_notification.delay(execution.id)

                logger.info(f"Task {task_id} executed successfully")

                return {"status": "success", "execution_id": execution.id, "result": task_result}

            except Exception as e:
                # Update execution record with error
                execution.status = TaskStatus.FAILED
                execution.completed_at = datetime.now(UTC)
                execution.error_message = str(e)
                await execution.save()

                # Update task last run
                task.last_run_at = datetime.now(UTC)
                await task.save()

                # Send error notifications
                if has_notifications:
                    send_task_notification.delay(execution.id)

                logger.error(f"Task {task_id} execution failed: {str(e)}")
                raise

        except Exception as e:
            logger.error(f"Error executing task {task_id}: {str(e)}")
            raise

    async def _execute_database_query(self, task: ScheduledTask, execution: TaskExecution) -> dict[str, Any]:
        """
        Execute a database query task

        Args:
            task: The scheduled task
            execution: The task execution record

        Returns:
            Dict containing query results
        """
        # Get database connection
        db_connection = await DatabaseConnection.get(str(task.database_connection_id))

        if not db_connection:
            raise ValueError(f"Database connection {task.database_connection_id} not found")

        # Execute query in thread pool — connectors are synchronous
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, _run_query_sync, db_connection, task.query, task.id)

    async def _execute_chart_generation(self, task: ScheduledTask, execution: TaskExecution) -> dict[str, Any]:
        """
        Execute a chart generation task

        Args:
            task: The scheduled task
            execution: The task execution record

        Returns:
            Dict containing chart generation results
        """
        # First execute the query
        query_result = await self._execute_database_query(task, execution)

        if not query_result.get("success"):
            raise ValueError("Query execution failed")

        chart_config = task.config.get("chart_config", {})

        from src.services.charts.chart_service import ChartService

        chart_service = ChartService()

        # Generate chart from query results
        chart_spec = await chart_service.generate_chart_spec(
            data=query_result.get("data", []),
            chart_type=chart_config.get("type", "bar"),
            title=chart_config.get("title", task.name),
            x_axis=chart_config.get("x_axis"),
            y_axis=chart_config.get("y_axis"),
        )

        # Save chart
        chart = await chart_service.save_chart(
            tenant_id=task.tenant_id,
            name=f"{task.name} - {datetime.now(UTC).isoformat()}",
            chart_type=chart_config.get("type", "bar"),
            chart_spec=chart_spec,
            query=task.query,
            database_connection_id=task.database_connection_id,
        )

        return {"success": True, "chart_id": chart.id, "query_result": query_result}
