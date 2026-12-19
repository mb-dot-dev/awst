"""Gateway to the SQS API."""

import json
from typing import TYPE_CHECKING, Self

from botocore.exceptions import BotoCoreError, ClientError

from awst.aws.errors import map_botocore_error
from awst.aws.models import AwsError, Page, QueueDetail, QueueNotFoundError, QueueSummary

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mypy_boto3_sqs import SQSClient
    from mypy_boto3_sqs.literals import QueueAttributeNameType

    type _Attributes = Mapping[QueueAttributeNameType, str]

_NOT_FOUND_CODES = frozenset({"AWS.SimpleQueueService.NonExistentQueue", "QueueDoesNotExist"})
_PURGE_IN_PROGRESS_CODES = frozenset({"AWS.SimpleQueueService.PurgeQueueInProgress", "PurgeQueueInProgress"})
_PURGE_IN_PROGRESS = "A purge already ran on this queue in the last 60 seconds."


class SqsGateway:
    """Access to SQS, returning plain data models."""

    def __init__(self: Self, client: SQSClient) -> None:
        self._client = client

    def list_queues(self: Self, next_token: str | None = None) -> Page[QueueSummary]:
        """Return one page of queues in the region.

        Raises AwsError for any credential, network, or API failure.
        """
        try:
            if next_token is None:
                response = self._client.list_queues()
            else:
                response = self._client.list_queues(NextToken=next_token)
        except (BotoCoreError, ClientError) as error:
            raise map_botocore_error(error) from error
        queues = tuple(_to_summary(url) for url in response.get("QueueUrls", []))
        return Page(items=queues, next_token=response.get("NextToken"))

    def get_queue(self: Self, url: str) -> QueueDetail:
        """Return one queue's message counts and settings.

        Raises QueueNotFoundError if the queue does not exist, AwsError for any other failure.
        """
        try:
            response = self._client.get_queue_attributes(QueueUrl=url, AttributeNames=["All"])
        except (BotoCoreError, ClientError) as error:
            raise _map_queue_error(error, url) from error
        return _to_detail(url, response.get("Attributes", {}))

    def purge_queue(self: Self, url: str) -> None:
        """Delete every message in the queue; SQS allows one purge per queue every 60 seconds.

        Raises QueueNotFoundError if the queue does not exist, AwsError for any other failure.
        """
        try:
            self._client.purge_queue(QueueUrl=url)
        except (BotoCoreError, ClientError) as error:
            raise _map_queue_error(error, url) from error


def _map_queue_error(error: BotoCoreError | ClientError, url: str) -> AwsError:
    code = error.response.get("Error", {}).get("Code") if isinstance(error, ClientError) else None
    if code in _NOT_FOUND_CODES:
        return QueueNotFoundError(f"Queue {_name(url)} does not exist.")
    if code in _PURGE_IN_PROGRESS_CODES:
        return AwsError(_PURGE_IN_PROGRESS)
    return map_botocore_error(error)


def _name(queue_url: str) -> str:
    return queue_url.rsplit("/", 1)[-1]


def _to_summary(queue_url: str) -> QueueSummary:
    # A page with no queues omits the QueueUrls key entirely; list_queues returns only URLs,
    # so the name is the last path segment and FIFO-ness comes from the mandatory .fifo suffix.
    name = _name(queue_url)
    return QueueSummary(name=name, is_fifo=name.endswith(".fifo"), url=queue_url)


def _to_detail(url: str, attributes: _Attributes) -> QueueDetail:
    def number(key: QueueAttributeNameType) -> int:
        return int(attributes.get(key, "0"))

    is_fifo = attributes.get("FifoQueue") == "true"
    dead_letter_arn, max_receive_count = _redrive(attributes.get("RedrivePolicy"))
    return QueueDetail(
        name=_name(url),
        url=url,
        arn=attributes.get("QueueArn", ""),
        is_fifo=is_fifo,
        available=number("ApproximateNumberOfMessages"),
        in_flight=number("ApproximateNumberOfMessagesNotVisible"),
        delayed=number("ApproximateNumberOfMessagesDelayed"),
        visibility_timeout_s=number("VisibilityTimeout"),
        retention_s=number("MessageRetentionPeriod"),
        delay_s=number("DelaySeconds"),
        receive_wait_s=number("ReceiveMessageWaitTimeSeconds"),
        max_message_size=number("MaximumMessageSize"),
        encryption=_encryption(attributes),
        content_based_dedup=attributes.get("ContentBasedDeduplication") == "true" if is_fifo else None,
        dead_letter_arn=dead_letter_arn,
        max_receive_count=max_receive_count,
    )


def _encryption(attributes: _Attributes) -> str:
    key = attributes.get("KmsMasterKeyId")
    if key:
        return f"SSE-KMS ({key})"
    if attributes.get("SqsManagedSseEnabled") == "true":
        return "SSE-SQS"
    return ""


def _redrive(policy: str | None) -> tuple[str | None, int | None]:
    # A policy that is missing or not the documented JSON shape means "no dead-letter queue" rather than a failed fetch.
    if not policy:
        return None, None
    try:
        parsed = json.loads(policy)
        return str(parsed["deadLetterTargetArn"]), int(parsed["maxReceiveCount"])
    except ValueError, KeyError, TypeError:
        return None, None
