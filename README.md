# Academic & Engineering Multimodal RAG with Amazon S3 Vectors & Gemini

This repository implements an end-to-end multimodal Retrieval-Augmented Generation (RAG) system for academic and engineering documents. It uses **Amazon S3 Vectors** for vector storage, **Google Gemini Embedding 2** (`gemini-embedding-2`) to create multimodal embeddings, and language models to generate answers grounded in retrieved document pages.

---
                    ┌──────────────┐
                    │ User question│
                    └──────┬───────┘
                           ↓
                    ┌──────────────┐
                    │ POST /query  │
                    │ query_rag()  │
                    └──────┬───────┘
                           ↓
               ┌────────────────────────┐
               │ agent.run()            │
               │ Select Nova or Gemini  │
               └────────────┬───────────┘
                            ↓
                ┌───────────────────────┐
                │ Language-model agent  │
                │ decides next action   │
                └───────┬─────────┬─────┘
                        │         │
        Greeting/casual  │         │ Academic question
                        ↓         ↓
                 ┌──────────┐  ┌─────────────────────┐
                 │ Respond  │  │ Search tool called  │
                 │ directly │  └──────────┬──────────┘
                 └────┬─────┘             ↓
                      │          ┌────────────────────┐
                      │          │ Embed question     │
                      │          │ (or question+image)│
                      │          └─────────┬──────────┘
                      │                    ↓
                      │          ┌────────────────────┐
                      │          │ Search S3 Vectors  │
                      │          └─────────┬──────────┘
                      │                    ↓
                      │            ┌───────────────┐
                      │            │ Matches found?│
                      │            └──────┬───┬────┘
                      │                 Yes   No
                      │                  ↓    ↓
                      │       ┌──────────────┐ ┌────────────────┐
                      │       │ Give matches │ │ Answer from the│
                      │       │ to the model │ │ model's general│
                      │       └──────┬───────┘ │ knowledge      │
                      │              │         └───────┬────────┘
                      │              ↓                 │
                      │       ┌──────────────┐         │
                      │       │ Generate     │         │
                      │       │ answer       │         │
                      │       └──────┬───────┘         │
                      └──────────────┴─────────────────┘
                                     ↓
                            ┌─────────────────┐
                            │ Return answer,  │
                            │ sources, images │
                            └─────────────────┘

## 🏗️ Architecture

```
[Academic & engineering documents (local / S3)]
            │
            ▼
 [Document Processor] ── Page images + Text snippets + Metadata
            │
            ▼
[Gemini Embedding 2] ── Multimodal embeddings
            │
            ▼
[Amazon S3 Vectors] ── Vector Bucket & Index (Cosine, Float32, 2KB filterable metadata)
            │
            ▼
[FastAPI / CLI Query] ── Tandem Vector Similarity + Metadata Filtering
            │
            ▼
 [Gemini Vision LLM] ── Rich, citation-backed answers with page context
```

---

## 🚀 Key Features

1. **Amazon S3 Vectors Integration**:
   - Uses native `s3vectors` client in `boto3`.
   - Automated creation and management of Vector Buckets (`create_vector_bucket`) and Vector Indexes (`create_index`).
   - Standard `float32` vector data type with `cosine` similarity metric.

2. **Native Metadata Filtering**:
   - Vector similarity search and metadata filter evaluation execute **in tandem** (pre-filtering), ensuring top-\(K\) results strictly satisfy filter conditions.
   - All metadata fields are **filterable by default**:
     - `document_name`: Filter by document filename.
     - `page_number`: Filter by exact page number or page ranges.
     - `total_pages`: Filter by total pages.
     - `source_uri`, `source_bucket`, `source_key`: Document lineage and provenance.
     - `file_size`, `ingested_at`, `text_snippet`: Document details and extracted text.

3. **Gemini Embedding 2**:
   - High-dimensional multimodal embeddings (`gemini-embedding-2`) capturing page layout, text, tables, diagrams, and other visual information.

4. **Dual Ingestion Pipelines**:
   - **Local Ingestion (`src/embedding_service/main.py`)**: Directly embeds all PDFs in `data/` and uploads to S3 Vectors.
   - **Cloud Event Ingestion (`src/embedding_service/s3_worker.py`)**: SQS-driven daemon that automatically triggers ingestion upon S3 PDF uploads (`ObjectCreated:*`).

5. **FastAPI Generation Service & CLI**:
   - REST API (`src/generation_service/app.py`) with `/query`, `/upload`, and `/health` endpoints.
   - CLI Query tool (`src/generation_service/query.py`) supporting `--filter-doc` and `--filter-page` flags.

---

## ⚙️ Environment Variables

Create a `.env` file in the root directory:

```env
# AWS region used by S3, S3 Vectors, and SQS
AWS_REGION=ap-southeast-2

# Amazon S3 Vectors Configuration
S3_VECTOR_BUCKET_NAME=your-vector-bucket
S3_VECTOR_INDEX_NAME=your-vector-index

# S3 Document Storage & SQS Ingestion (for Worker)
S3_BUCKET_NAME=your-document-bucket
SQS_QUEUE_NAME=ragpoc-queue
# Optional if the queue already exists; otherwise setup creates SQS_QUEUE_NAME.
SQS_QUEUE_URL=

# Google Gemini API Key
GEMINI_API_KEY=your_gemini_api_key

# IAM user or role used by boto3 in this project (never use the root ARN)
RAGPOC_IAM_PRINCIPAL_ARN=arn:aws:iam::123456789012:user/your-iam-user
```

## 🧰 Manage AWS RAG Resources

The root-level `manage_aws_rag.py` script automates the AWS resources and permissions used by the S3 ingestion flow. It reads the settings above from the project-root `.env` file. AWS credentials are taken from the normal boto3 credential chain (for example, an AWS CLI profile or environment credentials); do not put root-user access keys in the project.

Set `RAGPOC_IAM_PRINCIPAL_ARN` to the IAM user or role ARN matching the identity used by boto3. The script attaches a scoped inline runtime policy to that principal and configures the SQS queue policy and S3 notification. The identity running setup must already be authorized to create these resources and to call `iam:PutUserPolicy` or `iam:PutRolePolicy`; the script cannot grant itself that initial administrative permission. Root-user credentials are rejected. The IAM ARN identifies the principal; the region still comes from `AWS_REGION`.

### Create/configure resources

```bash
.venv/bin/python manage_aws_rag.py setup
```

Setup creates any missing document S3 bucket, S3 Vectors bucket/index, and SQS queue; attaches the scoped IAM runtime policy; adds the S3-to-SQS queue permission; and configures an `s3:ObjectCreated:*` notification. It is idempotent and preserves unrelated S3 notifications and SQS policy statements. If the vector index does not exist, setup makes one small Gemini embedding request to determine the correct index dimension.

After setup:

1. Start the ingestion worker in a separate terminal and leave it running:
   ```bash
   .venv/bin/python src/embedding_service/s3_worker.py
   ```
2. Upload a document to the configured document bucket using the RAGPoC UI or AWS console.
3. Check the worker output for the received SQS event, page/slide embedding, and vector upsert completion. Then query the document using the RAGPoC UI.

Uploads made before the S3 event notification is configured do not generate a new event retroactively; upload the document again after setup.

## 🧠 Generate and Store Embeddings

The project creates embeddings during **document ingestion**. The ingestion pipelines use Gemini Embedding 2 to create one vector per rendered PDF page or Word/PPT page/slide, then write those vectors to the configured S3 Vectors index. Extracted text snippets and document/page details are stored as metadata for retrieval and citations. You do not need to create embeddings manually in the AWS console.

### Prerequisites

- Run the AWS resource setup above, or otherwise ensure the document bucket, vector bucket/index, SQS queue, queue policy, and S3 `ObjectCreated` event notification exist and match the values in `.env`.
- Configure AWS CLI credentials for the IAM user or role set in `RAGPOC_IAM_PRINCIPAL_ARN`. Verify the active identity and region before ingesting:
  ```bash
  aws sts get-caller-identity
  ```
- Set `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) in the project-root `.env`. The key is used by Gemini Embedding 2; it is separate from AWS credentials.
- Activate the project environment, or use `.venv/bin/python` in the commands below. For PDF rendering, install Poppler if required by your platform (macOS: `brew install poppler`).
- Place documents in the local `data/` folder for local ingestion. The cloud worker accepts PDF, DOC/DOCX, and PPT/PPTX.

### Option A: Ingest local PDFs from `data/`

From the repository root:

```bash
.venv/bin/python src/embedding_service/main.py --no-interactive
```

This scans `data/*.pdf`, renders pages, extracts page text, calls Gemini Embedding 2 for each page image, and batches vector upserts into S3 Vectors. A successful run prints page embedding progress, `Upserted ... vectors to S3 Vectors`, and a completion message for each document. The interactive CLI is omitted by `--no-interactive`.

The local ingestion command skips files already recorded in `data/.processed_files.json` when the filename and file size match. To re-embed one changed or previously skipped file:

```bash
.venv/bin/python src/embedding_service/main.py \
  --file "your-file.pdf" --force --no-interactive
```

To force a complete re-embedding of every local PDF:

```bash
.venv/bin/python src/embedding_service/main.py --force --no-interactive
```

`--force` causes new embedding API calls and vector writes. Keep the same bucket, index, AWS region, and embedding model/dimension as the query service.

### Option B: Ingest documents uploaded to S3

Use this path when uploading from the web UI or directly to the configured document bucket:

1. In terminal 1, start the worker and keep it open:
   ```bash
   .venv/bin/python src/embedding_service/s3_worker.py
   ```
   It should print the AWS region, queue, vector bucket, and index, followed by `Waiting for S3 upload events`.
2. In terminal 2, start the API and UI if they are not already running:
   ```bash
   .venv/bin/uvicorn src.generation_service.app:app --host 127.0.0.1 --port 8080 --reload
   ```
   Open `http://localhost:8080` and upload the document. Alternatively, upload it to `S3_BUCKET_NAME` in the AWS Console.
3. Check the worker terminal for `Received message from SQS`, the document being processed page by page/slide by slide, and `Upserted ... to S3 Vectors`.
4. After the worker reports successful completion, ask a question about the document in the UI.

The S3 event notification only fires for uploads made after it is configured. Upload the document again if it was uploaded before setup. If the worker receives no event, verify `SQS_QUEUE_URL`, the bucket's event notification, queue policy, and that both resources are in `AWS_REGION`. If it receives a message but ingestion fails, check that the worker's AWS identity can read the S3 object and write to the configured vector index, and that the Gemini API key is valid.

### What to expect and how to troubleshoot

- Each page/slide is embedded separately; large documents can take time and make many Gemini API requests. The S3 worker pauses briefly between pages to reduce embedding rate-limit errors.
- Embedding vectors are stored in the S3 Vectors bucket/index; original uploaded files remain in the regular S3 document bucket.
- If setup/query reports `index not found`, confirm `S3_VECTOR_BUCKET_NAME`, `S3_VECTOR_INDEX_NAME`, `AWS_REGION`, and AWS account all match the ingestion output.
- If local ingestion reports that files were skipped, use `--force` only when you intend to recompute their embeddings.
- If ingestion reports a Gemini authentication, quota, or rate-limit error, check the API key/quota and worker output. Rate limits may require waiting before retrying.
- If the queue is empty, the worker will continue long-polling; this is normal while waiting for an upload event.

### Destroy resources and data

Stop the ingestion worker with `Ctrl+C`, then run:

```bash
.venv/bin/python manage_aws_rag.py destroy
```

The script prints the exact targets and requires typing a confirmation in this form:

```text
DELETE <document-bucket-name> <vector-bucket-name> <sqs-queue-name>
```

Destroy removes the managed S3 event notification, the script-managed SQS permission and IAM inline policy, every vector index/vector in the configured vector bucket, every object and version in the configured document bucket, and the SQS queue and its messages. **This is irreversible.** Setup can use buckets and indexes that already exist, so destroy can remove pre-existing content too. Review the printed targets and back up anything you need before confirming. It does not delete the IAM user/role itself or unrelated policies/resources.

---

## 📦 Installation

```bash
pip install -r src/embedding_service/requirements.txt
```

---

## 🏃 How to Run

### 1. Ingest Local Documents in `data/`
```bash
python3 src/embedding_service/main.py
```
This will:
1. Scan supported academic and engineering documents in the `data/` folder.
2. Generate Gemini Embedding 2 vectors.
3. Attach rich filterable metadata and upload to Amazon S3 Vectors.
4. Open an interactive question-answering CLI.

### 2. Start the FastAPI Service & Web UI
```bash
uvicorn src.generation_service.app:app --host 0.0.0.0 --port 8080 --reload
```
Once started:
- **Interactive Web UI**: Open your browser at [**http://localhost:8080**](http://localhost:8080) (or `http://localhost:8080/ui/`).
  - **Tab 1 (Upload)**: Upload new PDF documents directly to your S3 bucket.
  - **Tab 2 (Ask Questions & RAG Insights)**:
    - Query the S3 Vectors index with optional metadata filters (document filter & page number).
    - **Tables**: Rendered in clean, responsive tabular format.
    - **Code Blocks**: Formatted with syntax highlighting and a one-click copy button.
    - **Metadata & Citations**: Inspect retrieved vector keys, document names, page numbers, cosine distance scores, and text previews.
    - **Visual Page Inspector**: View rendered context pages and click to enlarge.
- Alternatively, open [`ui/index.html`](ui/index.html) directly in any modern browser.

#### Querying with Metadata Filter via curl:
```bash
# Query specific document
curl -X POST http://localhost:8080/query \
  -H "Content-Type: application/json" \
  -d '{
    "question": "What does this document say about diode forward voltage?",
    "document_name": "electronics_reference.pdf",
    "limit": 3
  }'

# Query with custom filter expression
curl -X POST http://localhost:8080/query \
  -H "Content-Type: application/json" \
  -d '{
    "question": "Summarize the key concepts on this page",
    "filter": {"document_name": "electronics_reference.pdf"},
    "limit": 2
  }'
```

### 3. Query via Command Line
```bash
# General query
python3 src/generation_service/query.py "Explain the key concept in this document"

# Query filtered by document name
python3 src/generation_service/query.py "What is the purpose of a diode?" --filter-doc "electronics_reference.pdf"

# Query filtered by specific page
python3 src/generation_service/query.py "Explain the circuit diagram" --filter-doc "electronics_reference.pdf" --filter-page 1
```

### 4. Run S3 Event Worker Daemon (Cloud Ingestion)
```bash
python3 src/embedding_service/s3_worker.py
```
