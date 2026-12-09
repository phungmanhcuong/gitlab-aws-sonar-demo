"""Where links live: DynamoDB in AWS, a dict for local runs.

boto3 is imported when a DynamoStore is built, not with this module: a run with the in-memory
store (laptop, most tests) never loads it. DynamoStore uses the low-level client, which starts
faster than boto3.resource; items therefore carry DynamoDB's type tags ("S" string, "N" number).
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from botocore.exceptions import ClientError
    from mypy_boto3_dynamodb.client import DynamoDBClient
    from mypy_boto3_dynamodb.type_defs import AttributeValueTypeDef


@dataclass(frozen=True)
class Link:
    code: str
    url: str
    created_at: str
    hits: int = 0


class LinkStore(Protocol):
    def add(self, code: str, url: str) -> Link | None:
        """Store a new link; None if the code is already taken."""

    def get(self, code: str) -> Link | None: ...

    def hit(self, code: str) -> Link | None:
        """Count one visit and return the link; None if it does not exist."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class MemoryStore:
    def __init__(self) -> None:
        self._links: dict[str, Link] = {}
        self._lock = threading.Lock()

    def add(self, code: str, url: str) -> Link | None:
        with self._lock:
            if code in self._links:
                return None
            link = Link(code=code, url=url, created_at=_now())
            self._links[code] = link
            return link

    def get(self, code: str) -> Link | None:
        with self._lock:
            return self._links.get(code)

    def hit(self, code: str) -> Link | None:
        with self._lock:
            link = self._links.get(code)
            if link is None:
                return None
            link = replace(link, hits=link.hits + 1)
            self._links[code] = link
            return link


class DynamoStore:
    def __init__(self, table_name: str) -> None:
        import boto3
        from botocore.exceptions import ClientError

        self._table_name = table_name
        self._client: DynamoDBClient = boto3.client("dynamodb")
        self._client_error: type[ClientError] = ClientError

    def add(self, code: str, url: str) -> Link | None:
        link = Link(code=code, url=url, created_at=_now())
        try:
            self._client.put_item(
                TableName=self._table_name,
                Item={
                    "code": {"S": code},
                    "url": {"S": url},
                    "created_at": {"S": link.created_at},
                    "hits": {"N": "0"},
                },
                ConditionExpression="attribute_not_exists(code)",
            )
        except self._client_error as err:
            if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return None
            raise
        return link

    def get(self, code: str) -> Link | None:
        item = self._client.get_item(TableName=self._table_name, Key={"code": {"S": code}}).get(
            "Item"
        )
        return None if item is None else _from_item(item)

    def hit(self, code: str) -> Link | None:
        try:
            result = self._client.update_item(
                TableName=self._table_name,
                Key={"code": {"S": code}},
                UpdateExpression="ADD hits :one",
                ConditionExpression="attribute_exists(code)",
                ExpressionAttributeValues={":one": {"N": "1"}},
                ReturnValues="ALL_NEW",
            )
        except self._client_error as err:
            if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return None
            raise
        return _from_item(result["Attributes"])


def _from_item(item: Mapping[str, AttributeValueTypeDef]) -> Link:
    return Link(
        code=item["code"]["S"],
        url=item["url"]["S"],
        created_at=item["created_at"]["S"],
        hits=int(item["hits"]["N"]) if "hits" in item else 0,
    )
