"""Tests for the SQS gateway."""

import json

import boto3
from botocore.stub import Stubber
from moto import mock_aws
import pytest

from awst.aws.models import AwsError, QueueNotFoundError
from awst.aws.sqs import SqsGateway, _to_summary


def _gateway() -> SqsGateway:
    return SqsGateway(boto3.client("sqs", region_name="eu-west-1"))


def _create_queue(name: str) -> None:
    client = boto3.client("sqs", region_name="eu-west-1")
    if name.endswith(".fifo"):
        client.create_queue(QueueName=name, Attributes={"FifoQueue": "true"})
    else:
        client.create_queue(QueueName=name)


@mock_aws
def test_list_queues_returns_queues_in_api_order_unsorted() -> None:
    for name in ("gamma", "alpha", "beta"):
        _create_queue(name)

    page = _gateway().list_queues()

    assert [queue.name for queue in page.items] == ["gamma", "alpha", "beta"]
    assert page.next_token is None


@mock_aws
def test_list_queues_marks_fifo_queues() -> None:
    _create_queue("orders.fifo")
    _create_queue("orders")

    queues = _gateway().list_queues().items

    # moto's list_queues returns creation order, not alphabetical, and the gateway no longer
    # sorts; this test only cares about correct FIFO detection, so compare order-independently.
    assert {(queue.name, queue.is_fifo) for queue in queues} == {("orders", False), ("orders.fifo", True)}


@mock_aws
def test_list_queues_returns_empty_list_for_empty_region() -> None:
    assert _gateway().list_queues().items == ()


def test_list_queues_forwards_next_token() -> None:
    client = boto3.client("sqs", region_name="eu-west-1")
    with Stubber(client) as stubber:
        stubber.add_response(
            "list_queues",
            {"QueueUrls": ["https://sqs.eu-west-1.amazonaws.com/123456789012/alpha"], "NextToken": "t1"},
            {},
        )
        stubber.add_response(
            "list_queues", {"QueueUrls": ["https://sqs.eu-west-1.amazonaws.com/123456789012/beta"]}, {"NextToken": "t1"}
        )

        first = SqsGateway(client).list_queues()
        second = SqsGateway(client).list_queues(first.next_token)

    assert first.next_token == "t1"
    assert [queue.name for queue in second.items] == ["beta"]
    assert second.next_token is None


def test_to_summary_takes_name_from_last_url_segment() -> None:
    summary = _to_summary("https://sqs.eu-west-1.amazonaws.com/123456789012/orders")

    assert summary.name == "orders"
    assert summary.is_fifo is False


def test_to_summary_detects_fifo_suffix() -> None:
    summary = _to_summary("https://sqs.eu-west-1.amazonaws.com/123456789012/orders.fifo")

    assert summary.name == "orders.fifo"
    assert summary.is_fifo is True


def test_list_queues_maps_client_error_to_aws_error() -> None:
    client = boto3.client("sqs", region_name="eu-west-1")
    with Stubber(client) as stubber:
        stubber.add_client_error("list_queues", service_error_code="AccessDenied", service_message="Access Denied")

        with pytest.raises(AwsError) as excinfo:
            SqsGateway(client).list_queues()

    assert excinfo.value.message == "Access Denied"


_URL = "https://sqs.eu-west-1.amazonaws.com/123456789012/orders"
_PURGE_IN_PROGRESS = "A purge already ran on this queue in the last 60 seconds."


def _queue_arn(url: str) -> str:
    client = boto3.client("sqs", region_name="eu-west-1")
    return client.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]


@mock_aws
def test_list_queues_keeps_queue_url() -> None:
    url = boto3.client("sqs", region_name="eu-west-1").create_queue(QueueName="orders")["QueueUrl"]

    (summary,) = _gateway().list_queues().items

    assert summary.url == url


@mock_aws
def test_get_queue_reads_counts_and_settings() -> None:
    client = boto3.client("sqs", region_name="eu-west-1")
    url = client.create_queue(
        QueueName="orders",
        Attributes={
            "VisibilityTimeout": "45",
            "MessageRetentionPeriod": "345600",
            "DelaySeconds": "0",
            "ReceiveMessageWaitTimeSeconds": "20",
        },
    )["QueueUrl"]
    for index in range(3):
        client.send_message(QueueUrl=url, MessageBody=f"m{index}")

    detail = _gateway().get_queue(url)

    assert detail.name == "orders"
    assert detail.url == url
    assert detail.arn.endswith(":orders")
    assert detail.is_fifo is False
    assert (detail.available, detail.in_flight, detail.delayed) == (3, 0, 0)
    assert detail.visibility_timeout_s == 45
    assert detail.retention_s == 345600
    assert detail.delay_s == 0
    assert detail.receive_wait_s == 20
    assert detail.max_message_size > 0
    assert detail.content_based_dedup is None


@mock_aws
def test_get_queue_fifo_reads_content_based_dedup() -> None:
    url = boto3.client("sqs", region_name="eu-west-1").create_queue(
        QueueName="orders.fifo", Attributes={"FifoQueue": "true", "ContentBasedDeduplication": "true"}
    )["QueueUrl"]

    detail = _gateway().get_queue(url)

    assert detail.is_fifo is True
    assert detail.content_based_dedup is True


@mock_aws
def test_get_queue_reads_redrive_policy() -> None:
    client = boto3.client("sqs", region_name="eu-west-1")
    dlq_arn = _queue_arn(client.create_queue(QueueName="orders-dlq")["QueueUrl"])
    policy = json.dumps({"deadLetterTargetArn": dlq_arn, "maxReceiveCount": 5})
    url = client.create_queue(QueueName="orders", Attributes={"RedrivePolicy": policy})["QueueUrl"]

    detail = _gateway().get_queue(url)

    assert detail.dead_letter_arn == dlq_arn
    assert detail.max_receive_count == 5


@mock_aws
def test_get_queue_without_redrive_policy_has_no_dead_letter() -> None:
    url = boto3.client("sqs", region_name="eu-west-1").create_queue(QueueName="orders")["QueueUrl"]

    detail = _gateway().get_queue(url)

    assert detail.dead_letter_arn is None
    assert detail.max_receive_count is None


def _stubbed_attributes(attributes: dict[str, str]) -> SqsGateway:
    client = boto3.client("sqs", region_name="eu-west-1")
    stubber = Stubber(client)
    base = {"QueueArn": "arn:aws:sqs:eu-west-1:123456789012:orders", "ApproximateNumberOfMessages": "1"}
    stubber.add_response("get_queue_attributes", {"Attributes": base | attributes})
    stubber.activate()
    return SqsGateway(client)


def test_get_queue_malformed_redrive_policy_has_no_dead_letter() -> None:
    detail = _stubbed_attributes({"RedrivePolicy": "not json"}).get_queue(_URL)

    assert detail.dead_letter_arn is None
    assert detail.max_receive_count is None
    assert detail.available == 1


@mock_aws
def test_get_queue_kms_encryption_label() -> None:
    url = boto3.client("sqs", region_name="eu-west-1").create_queue(
        QueueName="orders", Attributes={"KmsMasterKeyId": "alias/aws/sqs"}
    )["QueueUrl"]

    assert _gateway().get_queue(url).encryption == "SSE-KMS (alias/aws/sqs)"


def test_get_queue_sse_sqs_encryption_label() -> None:
    assert _stubbed_attributes({"SqsManagedSseEnabled": "true"}).get_queue(_URL).encryption == "SSE-SQS"


def test_get_queue_unencrypted_has_empty_label() -> None:
    assert _stubbed_attributes({"SqsManagedSseEnabled": "false"}).get_queue(_URL).encryption == ""


@mock_aws
def test_get_queue_missing_queue_raises_not_found() -> None:
    with pytest.raises(QueueNotFoundError, match="orders"):
        _gateway().get_queue(_URL)


@mock_aws
def test_purge_queue_empties_queue() -> None:
    client = boto3.client("sqs", region_name="eu-west-1")
    url = client.create_queue(QueueName="orders")["QueueUrl"]
    client.send_message(QueueUrl=url, MessageBody="a")
    client.send_message(QueueUrl=url, MessageBody="b")

    _gateway().purge_queue(url)

    assert _gateway().get_queue(url).available == 0


def test_purge_in_progress_maps_to_friendly_error() -> None:
    client = boto3.client("sqs", region_name="eu-west-1")
    with Stubber(client) as stubber:
        stubber.add_client_error("purge_queue", service_error_code="AWS.SimpleQueueService.PurgeQueueInProgress")
        with pytest.raises(AwsError) as raised:
            SqsGateway(client).purge_queue(_URL)

    assert raised.value.message == _PURGE_IN_PROGRESS
