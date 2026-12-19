"""Gateway to the Lambda API."""

from datetime import datetime
from typing import TYPE_CHECKING, Self

from botocore.exceptions import BotoCoreError, ClientError

from awst.aws.errors import map_botocore_error
from awst.aws.models import AwsError, FunctionDetail, FunctionNotFoundError, FunctionSummary, Page

if TYPE_CHECKING:
    from mypy_boto3_lambda import LambdaClient
    from mypy_boto3_lambda.type_defs import FunctionConfigurationResponseTypeDef, FunctionConfigurationTypeDef


class LambdaGateway:
    """Access to Lambda, returning plain data models."""

    def __init__(self: Self, client: LambdaClient) -> None:
        self._client = client

    def list_functions(self: Self, next_token: str | None = None) -> Page[FunctionSummary]:
        """Return one page of functions in the region.

        Raises AwsError for any credential, network, or API failure.
        """
        try:
            if next_token is None:
                response = self._client.list_functions()
            else:
                response = self._client.list_functions(Marker=next_token)
            functions = tuple(_to_summary(function) for function in response.get("Functions", []))
        except (BotoCoreError, ClientError, ValueError) as error:
            # ValueError: _to_summary rejects an unparseable LastModified string
            raise map_botocore_error(error) from error
        return Page(items=functions, next_token=response.get("NextMarker"))

    def get_function(self: Self, name: str) -> FunctionDetail:
        """Return one function's configuration, including its environment variables.

        Raises FunctionNotFoundError if the function does not exist, AwsError for any other failure.
        """
        try:
            return _to_detail(self._client.get_function_configuration(FunctionName=name))
        except (BotoCoreError, ClientError, ValueError) as error:
            # ValueError: _to_detail rejects an unparseable LastModified string
            raise _map_function_error(error, name) from error


def _map_function_error(error: BotoCoreError | ClientError | ValueError, name: str) -> AwsError:
    if isinstance(error, ClientError) and error.response.get("Error", {}).get("Code") == "ResourceNotFoundException":
        return FunctionNotFoundError(f"Function {name} does not exist.")
    return map_botocore_error(error)


def _to_summary(function: FunctionConfigurationTypeDef) -> FunctionSummary:
    # LastModified is an ISO-8601 string (e.g. "2026-01-01T12:00:00.000+0000"), unlike S3/CFN datetimes
    return FunctionSummary(
        name=function["FunctionName"],
        runtime=function.get("Runtime", ""),
        memory_mb=function.get("MemorySize", 0),
        timeout_s=function.get("Timeout", 0),
        modified=datetime.fromisoformat(function["LastModified"]),
    )


def _to_detail(function: FunctionConfigurationTypeDef | FunctionConfigurationResponseTypeDef) -> FunctionDetail:
    environment = function.get("Environment", {})
    variables = environment.get("Variables", {})
    error = environment.get("Error")
    environment_error = None if error is None else (error.get("Message") or error.get("ErrorCode") or "unknown error")
    return FunctionDetail(
        name=function["FunctionName"],
        arn=function.get("FunctionArn", ""),
        runtime=function.get("Runtime", ""),
        handler=function.get("Handler", ""),
        package_type=function.get("PackageType", "Zip"),
        code_size=function.get("CodeSize", 0),
        memory_mb=function.get("MemorySize", 0),
        timeout_s=function.get("Timeout", 0),
        architectures=tuple(function.get("Architectures", ["x86_64"])),
        state=function.get("State", ""),
        role=function.get("Role", ""),
        layers=tuple(layer["Arn"] for layer in function.get("Layers", []) if "Arn" in layer),
        modified=datetime.fromisoformat(function["LastModified"]),
        environment=tuple(sorted(variables.items())),
        environment_error=environment_error,
    )
