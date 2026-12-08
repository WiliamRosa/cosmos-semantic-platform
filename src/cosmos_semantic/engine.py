"""Engine entry point: model + connections -> executed queries."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa

from cosmos_semantic.compiler import SemanticGraph, compile_project
from cosmos_semantic.connectors import ConnectionsFile, Connector, DataSourceConfig, connect
from cosmos_semantic.errors import ModelError
from cosmos_semantic.loader import load_project
from cosmos_semantic.planner import CompiledQuery, Filter, Planner, Principal, QueryRequest


@dataclass
class QueryResult:
    compiled: CompiledQuery
    table: pa.Table

    def to_pylist(self) -> list[dict]:
        return self.table.to_pylist()


class Engine:
    def __init__(self, graph: SemanticGraph, connections: ConnectionsFile) -> None:
        self.graph = graph
        self.connections = connections
        self._connectors: dict[str, Connector] = {}

    @classmethod
    def from_paths(cls, model_path: str | Path, connections: ConnectionsFile) -> Engine:
        return cls(compile_project(load_project(model_path)), connections)

    def _source_name(self, name: str | None) -> str:
        name = name or self.connections.default
        if name is None:
            if len(self.connections.data_sources) == 1:
                return next(iter(self.connections.data_sources))
            raise ModelError("set `default` in connections.yml or `data_source` in the models")
        if name not in self.connections.data_sources:
            raise ModelError(f"data source `{name}` is not in connections.yml")
        return name

    def config(self, name: str | None = None) -> DataSourceConfig:
        return self.connections.data_sources[self._source_name(name)]

    def connector(self, name: str | None = None) -> Connector:
        key = self._source_name(name)
        if key not in self._connectors:
            self._connectors[key] = connect(self.connections.data_sources[key])
        return self._connectors[key]

    def compile(self, request: QueryRequest, principal: Principal | None = None) -> CompiledQuery:
        sources = {m.spec.data_source for m in self.graph.models.values()}
        config = self.config(next(iter(sources)) if len(sources) == 1 else None)
        compiled = Planner(self.graph, config.dialect, config.schema_map).plan(request, principal)
        actual = self.config(compiled.data_source)
        if actual is not config:
            compiled = Planner(self.graph, actual.dialect, actual.schema_map).plan(
                request, principal
            )
        return compiled

    def compile_values(
        self,
        dimension: str,
        principal: Principal | None = None,
        *,
        limit: int,
        filters: list[str | Filter] | None = None,
    ) -> CompiledQuery:
        """The distinct values of a dimension, in the dialect of its model's data source."""
        model = self.graph.models[self.graph.resolve_dimension(dimension).model]
        config = self.config(model.spec.data_source)
        planner = Planner(self.graph, config.dialect, config.schema_map)
        return planner.plan_values(dimension, principal, limit=limit, filters=filters)

    def compile_time_range(
        self,
        dimension: str,
        principal: Principal | None = None,
        *,
        filters: list[str | Filter] | None = None,
        as_of: dt.date | None = None,
        rules_as_of: dt.date | None = None,
    ) -> CompiledQuery:
        """The date range of a time dimension, in the dialect of its model's data source;
        with ``as_of``, up to that day and under that "today" (DEC-64)."""
        model = self.graph.models[self.graph.resolve_dimension(dimension).model]
        config = self.config(model.spec.data_source)
        planner = Planner(self.graph, config.dialect, config.schema_map)
        return planner.plan_time_range(
            dimension, principal, filters=filters, as_of=as_of, rules_as_of=rules_as_of
        )

    def query(self, request: QueryRequest, principal: Principal | None = None) -> QueryResult:
        compiled = self.compile(request, principal)
        table = self.connector(compiled.data_source).execute(compiled.sql, max_rows=request.limit)
        return QueryResult(compiled, table)

    def close(self) -> None:
        for connector in self._connectors.values():
            connector.close()
        self._connectors.clear()
