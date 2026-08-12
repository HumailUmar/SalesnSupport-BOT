"""Pydantic schemas for dashboard statistics."""

from datetime import datetime

from pydantic import BaseModel


class TrendDatapoint(BaseModel):
    date: str
    count: int


class DashboardTrends(BaseModel):
    conversations: list[TrendDatapoint] = []
    messages: list[TrendDatapoint] = []
    documents: list[TrendDatapoint] = []


class DashboardStatsResponse(BaseModel):
    total_conversations: int
    active_conversations: int
    total_agents: int
    total_documents: int
    total_skills: int
    messages_today: int
    avg_response_time: float
    satisfaction_rate: float
    trends: DashboardTrends


class StatsOverviewResponse(BaseModel):
    total_conversations: int
    active_conversations: int
    closed_conversations: int
    total_messages: int
    messages_today: int
    total_agents: int
    total_documents: int
    total_skills: int
    first_response_time_avg_seconds: float | None = None
    avg_response_time_seconds: float | None = None
    resolution_rate: float


class TrendsResponse(BaseModel):
    metric: str
    days: int
    data: list[TrendDatapoint]


class AgentStats(BaseModel):
    customer_id: str
    customer_name: str
    total_conversations: int
    active_conversations: int
    messages_today: int
    avg_response_time_seconds: float | None = None


class AgentStatsResponse(BaseModel):
    agents: list[AgentStats]


class DashboardActivity(BaseModel):
    id: str
    type: str
    description: str
    timestamp: datetime


class RetrievalStatsResponse(BaseModel):
    period_days: int
    total_searches: int
    zero_result_count: int
    zero_result_rate: float
    avg_duration_ms: float
    top_zero_result_queries: list[dict]
