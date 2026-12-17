#!/usr/bin/env python3
"""Create or destroy the AWS resources used by the RAGPoC S3 ingestion flow."""

from __future__ import annotations

import argparse
import json
import os
import sys
from urllib.parse import urlparse

import boto3
from botocore.exceptions import ClientError
from dotenv import load_dotenv


PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(PROJECT_ROOT, ".env"))

REGION = os.getenv("AWS_REGION", "").strip().strip('"\'')
DOCUMENT_BUCKET = os.getenv("S3_BUCKET_NAME", "academic-rag-documents-493116771407").strip().strip('"\'')
VECTOR_BUCKET = (
    os.getenv("S3_VECTOR_BUCKET_NAME")
    or os.getenv("VECTOR_BUCKET_NAME")
    or "financial-rag-vectors"
).strip().strip('"\'')
VECTOR_INDEX = (
    os.getenv("S3_VECTOR_INDEX_NAME")
    or os.getenv("INDEX_NAME")
    or os.getenv("COLLECTION_NAME")
    or "financial-index"
).strip().strip('"\'')
QUEUE_URL = os.getenv("SQS_QUEUE_URL", "").strip().strip('"\'')
QUEUE_NAME = os.getenv("SQS_QUEUE_NAME", "ragpoc-queue").strip().strip('"\'')
EMBEDDING_MODEL = os.getenv("GEMINI_EMBEDDING_MODEL", "gemini-embedding-2").strip().strip('"\'')
IAM_PRINCIPAL_ARN = os.getenv("RAGPOC_IAM_PRINCIPAL_ARN", "").strip().strip('"\'')
IAM_POLICY_NAME = "RAGPoCScopedRuntimeAccess"
NOTIFICATION_ID = "ragpoc-s3-object-created"


def clients():
    return (
        boto3.client("s3", region_name=REGION),
        boto3.client("sqs", region_name=REGION),
        boto3.client("s3vectors", region_name=REGION),
        boto3.client("sts", region_name=REGION),
        boto3.client("iam"),
    )


def parse_principal_arn(principal_arn: str, account_id: str, caller_arn: str) -> tuple[str, str]:
    parts = principal_arn.split(":", 5)
    if len(parts) != 6 or parts[0] != "arn" or parts[2] != "iam" or parts[4] != account_id:
        raise ValueError("RAGPOC_IAM_PRINCIPAL_ARN must be an IAM user or role ARN in the active AWS account.")

    principal_type, separator, principal_path = parts[5].partition("/")
    if not separator or principal_type not in ("user", "role") or not principal_path:
        raise ValueError("RAGPOC_IAM_PRINCIPAL_ARN must identify an IAM user or role, not the root user.")

    caller_parts = caller_arn.split(":", 5)
    if len(caller_parts) != 6 or caller_parts[4] != account_id:
        raise ValueError("Unable to verify that the configured IAM principal matches the active AWS credentials.")

    if principal_type == "user":
        if caller_arn != principal_arn:
            raise ValueError("Configured IAM user ARN does not match the AWS identity currently running setup.")
        name = principal_path.rsplit("/", 1)[-1]
    else:
        is_direct_role = caller_arn == principal_arn
        is_assumed_role = (
            caller_parts[2] == "sts"
            and caller_parts[5].startswith("assumed-role/")
            and caller_parts[5].split("/")[1:2] == [principal_path.rsplit("/", 1)[-1]]
        )
        if not (is_direct_role or is_assumed_role):
            raise ValueError("Configured IAM role ARN does not match the AWS identity currently running setup.")
        name = principal_path.rsplit("/", 1)[-1]
    return principal_type, name


def managed_runtime_policy(account_id: str, queue_name: str) -> dict:
    vector_bucket_arn = f"arn:aws:s3vectors:{REGION}:{account_id}:bucket/{VECTOR_BUCKET}"
    vector_index_arn = f"{vector_bucket_arn}/index/{VECTOR_INDEX}"
    document_bucket_arn = f"arn:aws:s3:::{DOCUMENT_BUCKET}"
    queue_arn = f"arn:aws:sqs:{REGION}:{account_id}:{queue_name}"
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "ManageRagPoCDocumentBucket",
                "Effect": "Allow",
                "Action": [
                    "s3:CreateBucket",
                    "s3:DeleteBucket",
                    "s3:GetBucketLocation",
                    "s3:GetBucketNotification",
                    "s3:ListBucket",
                    "s3:ListBucketVersions",
                    "s3:PutBucketNotification",
                ],
                "Resource": document_bucket_arn,
            },
            {
                "Sid": "ManageRagPoCDocuments",
                "Effect": "Allow",
                "Action": [
                    "s3:DeleteObject",
                    "s3:DeleteObjectVersion",
                    "s3:GetObject",
                    "s3:PutObject",
                ],
                "Resource": f"{document_bucket_arn}/*",
            },
            {
                "Sid": "CreateOnlyConfiguredRagPoCQueue",
                "Effect": "Allow",
                "Action": "sqs:CreateQueue",
                "Resource": "*",
                "Condition": {"StringEquals": {"sqs:QueueName": queue_name}},
            },
            {
                "Sid": "UseConfiguredRagPoCQueue",
                "Effect": "Allow",
                "Action": [
                    "sqs:DeleteMessage",
                    "sqs:DeleteQueue",
                    "sqs:GetQueueAttributes",
                    "sqs:GetQueueUrl",
                    "sqs:ReceiveMessage",
                    "sqs:SendMessage",
                    "sqs:SetQueueAttributes",
                ],
                "Resource": queue_arn,
            },
            {
                "Sid": "ManageConfiguredRagPoCVectorBucket",
                "Effect": "Allow",
                "Action": [
                    "s3vectors:CreateVectorBucket",
                    "s3vectors:DeleteVectorBucket",
                    "s3vectors:GetVectorBucket",
                    "s3vectors:ListIndexes",
                ],
                "Resource": vector_bucket_arn,
            },
            {
                "Sid": "ManageConfiguredRagPoCVectorIndex",
                "Effect": "Allow",
                "Action": [
                    "s3vectors:CreateIndex",
                    "s3vectors:DeleteIndex",
                    "s3vectors:DeleteVectors",
                    "s3vectors:GetIndex",
                    "s3vectors:GetVectors",
                    "s3vectors:ListVectors",
                    "s3vectors:PutVectors",
                    "s3vectors:QueryVectors",
                ],
                "Resource": vector_index_arn,
            },
            {
                "Sid": "RemoveOnlyThisRagPoCInlinePolicy",
                "Effect": "Allow",
                "Action": [
                    "iam:DeleteRolePolicy",
                    "iam:DeleteUserPolicy",
                ],
                "Resource": IAM_PRINCIPAL_ARN,
            },
        ],
    }


def apply_runtime_policy(iam, account_id: str, caller_arn: str) -> tuple[str, str]:
    if not IAM_PRINCIPAL_ARN:
        raise ValueError(
            "Set RAGPOC_IAM_PRINCIPAL_ARN in .env to the IAM user or role ARN used by this project."
        )
    principal_type, principal_name = parse_principal_arn(
        IAM_PRINCIPAL_ARN,
        account_id,
        caller_arn,
    )
    queue_name = urlparse(QUEUE_URL).path.rstrip("/").rsplit("/", 1)[-1] if QUEUE_URL else QUEUE_NAME
    policy_document = json.dumps(managed_runtime_policy(account_id, queue_name))
    if principal_type == "user":
        iam.put_user_policy(
            UserName=principal_name,
            PolicyName=IAM_POLICY_NAME,
            PolicyDocument=policy_document,
        )
    else:
        iam.put_role_policy(
            RoleName=principal_name,
            PolicyName=IAM_POLICY_NAME,
            PolicyDocument=policy_document,
        )
    print(f"Attached scoped inline runtime policy {IAM_POLICY_NAME} to {IAM_PRINCIPAL_ARN}")
    return principal_type, principal_name


def remove_runtime_policy(iam, principal_type: str, principal_name: str) -> None:
    if principal_type == "user":
        iam.delete_user_policy(UserName=principal_name, PolicyName=IAM_POLICY_NAME)
    else:
        iam.delete_role_policy(RoleName=principal_name, PolicyName=IAM_POLICY_NAME)
    print(f"Removed inline IAM policy {IAM_POLICY_NAME}")


def get_queue(sqs, sts, create: bool) -> tuple[str, str]:
    account_id = sts.get_caller_identity()["Account"]
    queue_url = QUEUE_URL
    if queue_url:
        parsed = urlparse(queue_url)
        if parsed.hostname != f"sqs.{REGION}.amazonaws.com":
            raise ValueError(f"SQS_QUEUE_URL must be in AWS_REGION {REGION}.")
        parts = parsed.path.strip("/").split("/")
        if len(parts) != 2 or parts[0] != account_id or not parts[1]:
            raise ValueError(
                "SQS_QUEUE_URL must belong to the AWS account currently selected by boto3 credentials."
            )
        queue_name = parts[1]
        try:
            response = sqs.get_queue_url(QueueName=queue_name, QueueOwnerAWSAccountId=account_id)
            queue_url = response["QueueUrl"]
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") not in ("AWS.SimpleQueueService.NonExistentQueue", "QueueDoesNotExist"):
                raise
            if not create:
                return "", ""
            queue_url = ""
    else:
        queue_name = QUEUE_NAME
        try:
            queue_url = sqs.get_queue_url(
                QueueName=queue_name,
                QueueOwnerAWSAccountId=account_id,
            )["QueueUrl"]
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") not in ("AWS.SimpleQueueService.NonExistentQueue", "QueueDoesNotExist"):
                raise
            if not create:
                return "", ""
            queue_url = ""

    if not queue_url and create:
        response = sqs.create_queue(
            QueueName=queue_name,
            Attributes={"SqsManagedSseEnabled": "true"},
        )
        queue_url = response["QueueUrl"]
        print(f"Created SQS queue: {queue_url}")

    if queue_url:
        attrs = sqs.get_queue_attributes(
            QueueUrl=queue_url,
            AttributeNames=["QueueArn", "Policy", "SqsManagedSseEnabled"],
        )["Attributes"]
        return queue_url, attrs["QueueArn"]
    return "", ""


def ensure_document_bucket(s3) -> None:
    try:
        s3.head_bucket(Bucket=DOCUMENT_BUCKET)
    except ClientError as error:
        status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        code = error.response.get("Error", {}).get("Code", "")
        if status not in (404, 301) and code not in ("404", "NoSuchBucket", "NotFound"):
            raise
        if status == 301:
            raise RuntimeError(
                f"Bucket {DOCUMENT_BUCKET!r} exists in a different region or account; refusing to use it."
            ) from error
        create_args = {"Bucket": DOCUMENT_BUCKET}
        if REGION != "us-east-1":
            create_args["CreateBucketConfiguration"] = {"LocationConstraint": REGION}
        s3.create_bucket(**create_args)
        print(f"Created S3 document bucket: {DOCUMENT_BUCKET}")
        return

    location = s3.get_bucket_location(Bucket=DOCUMENT_BUCKET).get("LocationConstraint") or "us-east-1"
    if location != REGION:
        raise RuntimeError(
            f"Document bucket {DOCUMENT_BUCKET!r} is in {location}, but AWS_REGION is {REGION}."
        )
    print(f"S3 document bucket exists: {DOCUMENT_BUCKET}")


def ensure_vector_resources(vectors) -> None:
    try:
        vectors.get_vector_bucket(vectorBucketName=VECTOR_BUCKET)
        print(f"S3 Vectors bucket exists: {VECTOR_BUCKET}")
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") not in (
            "NotFoundException",
            "ResourceNotFoundException",
            "404",
        ):
            raise
        vectors.create_vector_bucket(vectorBucketName=VECTOR_BUCKET)
        print(f"Created S3 Vectors bucket: {VECTOR_BUCKET}")

    try:
        info = vectors.get_index(vectorBucketName=VECTOR_BUCKET, indexName=VECTOR_INDEX)
        print(
            f"S3 Vectors index exists: {VECTOR_INDEX} "
            f"(dimension {info.get('index', {}).get('dimension')})"
        )
        return
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") not in (
            "NotFoundException",
            "ResourceNotFoundException",
            "404",
        ):
            raise

    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError(
            "The vector bucket was ensured, but the index is missing. Set GEMINI_API_KEY "
            "(or GOOGLE_API_KEY) so the script can determine the exact embedding dimension."
        )

    from google import genai

    client = genai.Client(api_key=api_key)
    result = client.models.embed_content(
        model=EMBEDDING_MODEL,
        contents="RAGPoC index dimension check",
    )
    dimension = len(result.embeddings[0].values)
    if dimension <= 0:
        raise RuntimeError("Embedding provider returned an empty vector; cannot create the index.")

    vectors.create_index(
        vectorBucketName=VECTOR_BUCKET,
        indexName=VECTOR_INDEX,
        dataType="float32",
        dimension=dimension,
        distanceMetric="cosine",
    )
    print(f"Created S3 Vectors index: {VECTOR_INDEX} (dimension {dimension}, cosine)")


def add_s3_send_permission(sqs, queue_url: str, queue_arn: str, account_id: str) -> None:
    attrs = sqs.get_queue_attributes(
        QueueUrl=queue_url,
        AttributeNames=["Policy"],
    ).get("Attributes", {})
    policy = json.loads(attrs["Policy"]) if attrs.get("Policy") else {
        "Version": "2012-10-17",
        "Statement": [],
    }
    if not isinstance(policy.get("Statement"), list):
        raise ValueError("Existing SQS queue policy has an unexpected Statement format.")

    statement = {
        "Sid": "AllowRagPoCBucketNotifications",
        "Effect": "Allow",
        "Principal": {"Service": "s3.amazonaws.com"},
        "Action": "sqs:SendMessage",
        "Resource": queue_arn,
        "Condition": {
            "ArnEquals": {"aws:SourceArn": f"arn:aws:s3:::{DOCUMENT_BUCKET}"},
            "StringEquals": {"aws:SourceAccount": account_id},
        },
    }
    policy["Statement"] = [
        item for item in policy["Statement"]
        if item.get("Sid") != statement["Sid"]
    ]
    policy["Statement"].append(statement)
    sqs.set_queue_attributes(
        QueueUrl=queue_url,
        Attributes={"Policy": json.dumps(policy)},
    )


def ensure_bucket_notification(s3, queue_arn: str) -> None:
    config = s3.get_bucket_notification_configuration(Bucket=DOCUMENT_BUCKET)
    config.pop("ResponseMetadata", None)
    queue_configs = config.setdefault("QueueConfigurations", [])
    managed_config = next(
        (item for item in queue_configs if item.get("Id") == NOTIFICATION_ID),
        None,
    )
    if managed_config is None:
        managed_config = next(
            (item for item in queue_configs if
            item.get("QueueArn") == queue_arn
            and item.get("Events") == ["s3:ObjectCreated:*"]
            and not item.get("Filter")),
            None,
        )
    if managed_config is not None:
        managed_config["Id"] = NOTIFICATION_ID
        queue_configs[:] = [
            item for item in queue_configs
            if item is managed_config or item.get("Id") != NOTIFICATION_ID
        ]
    else:
        queue_configs.append({
            "Id": NOTIFICATION_ID,
            "QueueArn": queue_arn,
            "Events": ["s3:ObjectCreated:*"],
        })

    s3.put_bucket_notification_configuration(
        Bucket=DOCUMENT_BUCKET,
        NotificationConfiguration=config,
    )
    print(f"Configured S3 ObjectCreated notifications: {DOCUMENT_BUCKET} -> {QUEUE_NAME}")


def setup() -> None:
    s3, sqs, vectors, sts, iam = clients()
    identity = sts.get_caller_identity()
    account_id = identity["Account"]
    apply_runtime_policy(iam, account_id, identity["Arn"])
    ensure_document_bucket(s3)
    ensure_vector_resources(vectors)
    queue_url, queue_arn = get_queue(sqs, sts, create=True)
    add_s3_send_permission(sqs, queue_url, queue_arn, account_id)
    ensure_bucket_notification(s3, queue_arn)
    print("\nRAGPoC AWS resources are ready.")
    if not QUEUE_URL:
        print(f"Add this to the project .env as SQS_QUEUE_URL={queue_url}")
    print("Upload a document after setup to trigger ingestion.")


def empty_document_bucket(s3) -> None:
    try:
        s3.head_bucket(Bucket=DOCUMENT_BUCKET)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in ("404", "NoSuchBucket", "NotFound"):
            return
        raise

    versioning = s3.get_bucket_versioning(Bucket=DOCUMENT_BUCKET).get("Status")
    if versioning in ("Enabled", "Suspended"):
        paginator = s3.get_paginator("list_object_versions")
        objects = []
        for page in paginator.paginate(Bucket=DOCUMENT_BUCKET):
            objects.extend(
                {"Key": item["Key"], "VersionId": item["VersionId"]}
                for item in page.get("Versions", []) + page.get("DeleteMarkers", [])
            )
        for start in range(0, len(objects), 1000):
            result = s3.delete_objects(
                Bucket=DOCUMENT_BUCKET,
                Delete={"Objects": objects[start:start + 1000], "Quiet": True},
            )
            if result.get("Errors"):
                raise RuntimeError(f"Failed deleting some S3 object versions: {result['Errors']}")
    else:
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=DOCUMENT_BUCKET):
            objects = [{"Key": item["Key"]} for item in page.get("Contents", [])]
            for start in range(0, len(objects), 1000):
                result = s3.delete_objects(
                    Bucket=DOCUMENT_BUCKET,
                    Delete={"Objects": objects[start:start + 1000], "Quiet": True},
                )
                if result.get("Errors"):
                    raise RuntimeError(f"Failed deleting some S3 objects: {result['Errors']}")
    s3.delete_bucket(Bucket=DOCUMENT_BUCKET)
    print(f"Deleted S3 document bucket and its contents: {DOCUMENT_BUCKET}")


def remove_bucket_notification(s3) -> None:
    try:
        config = s3.get_bucket_notification_configuration(Bucket=DOCUMENT_BUCKET)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in ("404", "NoSuchBucket", "NotFound"):
            return
        raise
    config.pop("ResponseMetadata", None)
    config["QueueConfigurations"] = [
        item for item in config.get("QueueConfigurations", [])
        if item.get("Id") != NOTIFICATION_ID
    ]
    if not config.get("QueueConfigurations"):
        config.pop("QueueConfigurations", None)
    s3.put_bucket_notification_configuration(
        Bucket=DOCUMENT_BUCKET,
        NotificationConfiguration=config,
    )


def delete_vector_resources(vectors) -> None:
    try:
        vectors.get_vector_bucket(vectorBucketName=VECTOR_BUCKET)
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in (
            "NotFoundException",
            "ResourceNotFoundException",
            "404",
        ):
            return
        raise

    next_token = None
    indexes = []
    while True:
        kwargs = {"vectorBucketName": VECTOR_BUCKET}
        if next_token:
            kwargs["nextToken"] = next_token
        response = vectors.list_indexes(**kwargs)
        indexes.extend(item["indexName"] for item in response.get("indexes", []))
        next_token = response.get("nextToken")
        if not next_token:
            break

    for index_name in indexes:
        next_token = None
        keys_to_delete = []
        while True:
            kwargs = {
                "vectorBucketName": VECTOR_BUCKET,
                "indexName": index_name,
                "maxResults": 500,
                "returnMetadata": False,
                "returnData": False,
            }
            if next_token:
                kwargs["nextToken"] = next_token
            response = vectors.list_vectors(**kwargs)
            keys_to_delete.extend(item["key"] for item in response.get("vectors", []))
            next_token = response.get("nextToken")
            if not next_token:
                break
        for start in range(0, len(keys_to_delete), 500):
            vectors.delete_vectors(
                vectorBucketName=VECTOR_BUCKET,
                indexName=index_name,
                keys=keys_to_delete[start:start + 500],
            )
        vectors.delete_index(vectorBucketName=VECTOR_BUCKET, indexName=index_name)
        print(f"Deleted vector index: {index_name}")

    vectors.delete_vector_bucket(vectorBucketName=VECTOR_BUCKET)
    print(f"Deleted S3 Vectors bucket: {VECTOR_BUCKET}")


def remove_queue_permission(sqs, queue_url: str) -> None:
    attrs = sqs.get_queue_attributes(QueueUrl=queue_url, AttributeNames=["QueueArn", "Policy"]).get("Attributes", {})
    if not attrs.get("Policy"):
        return
    policy = json.loads(attrs["Policy"])
    policy["Statement"] = [
        item for item in policy.get("Statement", [])
        if item.get("Sid") != "AllowRagPoCBucketNotifications"
    ]
    sqs.set_queue_attributes(QueueUrl=queue_url, Attributes={"Policy": json.dumps(policy)})


def destroy() -> None:
    s3, sqs, vectors, sts, iam = clients()
    identity = sts.get_caller_identity()
    account_id = identity["Account"]
    queue_url, queue_arn = get_queue(sqs, sts, create=False)
    expected = f"DELETE {DOCUMENT_BUCKET} {VECTOR_BUCKET} {QUEUE_NAME}"
    print("This will permanently delete:")
    print(f"  S3 document bucket and all objects/versions: {DOCUMENT_BUCKET}")
    print(f"  S3 Vectors bucket, every index, and every vector: {VECTOR_BUCKET}")
    print(f"  SQS queue and messages: {queue_url or QUEUE_NAME} (if it exists)")
    print("  The RAGPoC S3 event notification and queue permission")
    print("\nThis cannot be undone.")
    confirmation = input(f"\nType exactly '{expected}' to continue: ").strip()
    if confirmation != expected:
        print("Confirmation did not match; nothing was deleted.")
        return

    remove_bucket_notification(s3)
    delete_vector_resources(vectors)
    empty_document_bucket(s3)
    if queue_url:
        remove_queue_permission(sqs, queue_url)
        sqs.delete_queue(QueueUrl=queue_url)
        print(f"Deleted SQS queue: {queue_url}")
    if IAM_PRINCIPAL_ARN:
        principal_type, principal_name = parse_principal_arn(
            IAM_PRINCIPAL_ARN,
            account_id,
            identity["Arn"],
        )
        try:
            remove_runtime_policy(iam, principal_type, principal_name)
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") != "NoSuchEntity":
                raise
    print("\nRAGPoC AWS resources have been destroyed.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("setup", "destroy"))
    args = parser.parse_args()

    required = {
        "AWS_REGION": REGION,
        "S3_BUCKET_NAME": DOCUMENT_BUCKET,
        "S3_VECTOR_BUCKET_NAME": VECTOR_BUCKET,
        "S3_VECTOR_INDEX_NAME": VECTOR_INDEX,
    }
    missing = [key for key, value in required.items() if not value]
    if missing:
        parser.error(f"Missing configuration values: {', '.join(missing)}")

    try:
        if args.command == "setup":
            setup()
        else:
            destroy()
    except (ClientError, ValueError, RuntimeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
