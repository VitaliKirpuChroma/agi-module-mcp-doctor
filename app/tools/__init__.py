"""MCP Doctor's tools for the agent, made from the doctor and the jobs."""

from typing import List

from kit import Jobs, Tool

from ..doctor import Doctor
from .calling import CallTool, FuzzServer
from .grading import ExportReport, LintServer
from .servers import GetStatus, InspectServer, ListServers
from .snapshots import CompareSnapshots, SnapshotServer


def all_tools(doctor: Doctor, jobs: Jobs) -> List[Tool]:
    return [InspectServer(doctor), LintServer(doctor, jobs), CallTool(doctor), FuzzServer(doctor, jobs),
            SnapshotServer(doctor), CompareSnapshots(doctor), ListServers(doctor), ExportReport(doctor),
            GetStatus(doctor, jobs)]
