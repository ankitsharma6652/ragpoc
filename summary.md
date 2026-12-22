# RAGPoC: Core Concept and Interview Summary

## Project in one sentence

This project is a Generative AI proof of concept for answering questions about technical documents using page-level multimodal embeddings, vector retrieval, and an LLM.

## Ingestion flow

For each PDF page:

1. The document processor renders the page as a PIL image in memory.
2. `GeminiEmbedder.embed_image(page_img)` sends the image to Gemini Embedding 2 and receives a numeric vector.
3. The code also converts the page image to a Base64 JPEG string. During ingestion, this string is placed in a temporary in-memory batch.
4. The vector manager writes the vector and metadata (such as document name, page number, source, and text snippet) to Amazon S3 Vectors.
5. The original PDF remains the source file: in regular S3 for the S3-upload workflow, or in the local `data/` directory for local ingestion.

**The ingestion-time Base64 page image is not persisted.** `insert_image_embeddings()` accepts the Base64 strings, but the current implementation does not write them into S3 Vectors or to a local image file.

## Query flow and source-page images

1. The user's question is embedded as text—or together with an attached image for a multimodal question.
2. S3 Vectors searches the stored page embeddings and returns matching vectors with metadata.
3. The metadata identifies the source document and page number; the vector itself is not converted back into an image.
4. For PDF results, the query tool finds the original PDF locally or downloads it from regular S3, then renders the matching page again.
5. The newly rendered page is converted to Base64 in memory. It can be passed to the answer model as image content and returned by the API for display in the UI.

```text
Ingestion:
PDF page → rendered image → Gemini image embedding → vector + metadata in S3 Vectors
                       └→ temporary Base64 string; not persisted

Query:
question → question embedding → S3 Vectors search → document/page metadata
                                                   → original PDF
                                                   → render matching page again
                                                   → temporary Base64 for model/UI
```

## What “page-level multimodal” means here

The embedding represents the rendered page image, allowing visual page content such as diagrams, charts, tables, and layout to contribute to retrieval. The implementation also extracts a text snippet and stores it as metadata. This is page-level indexing, not conventional splitting of extracted text into many smaller chunks.

## Implemented application flow vs. Advanced RAG design

The application agent in `src/generation_service/agent.py` is created with a retrieval tool. Its prompt instructs it to search for academic questions, and the tool embeds the query, searches S3 Vectors, and returns matching page context.

The lecture transcript also describes a more elaborate Advanced RAG graph: question rewriting, topic classification, retrieval grading, question refinement/retrieval retries, off-topic response, and internet-search fallback. Those steps should be described as a design or learning objective unless the specific graph implementation being discussed contains them. They are not explicit nodes in the current `AcademicRAGAgent` implementation.

## Interview-safe project description

> “At [Company], I worked on an internal Generative AI proof of concept for question answering over technical documents. The ingestion pipeline rendered documents page by page, generated multimodal embeddings with Gemini Embedding 2, and stored vectors with source metadata in Amazon S3 Vectors. At query time, the application embedded the question, retrieved relevant pages, and used an LLM to generate an answer. For source display, it used the returned document and page metadata to render the matching page again from the original PDF. The PoC explored whether visual page-level retrieval could help preserve information in diagrams, tables, and layout.”

Replace the company and personal-contribution details with facts that are accurate for your work. Do not claim production deployment, measured accuracy gains, or implementation of the Advanced RAG graph unless you can verify those claims.

## Key files

- `src/embedding_service/document_processor.py`: renders PDF pages and provides image/Base64 utilities.
- `src/embedding_service/embedder.py`: calls Gemini Embedding 2 for image, text, or multimodal embeddings.
- `src/embedding_service/main.py`: local PDF ingestion path.
- `src/embedding_service/s3_worker.py`: SQS-driven S3 document ingestion path.
- `src/embedding_service/s3_vector_manager.py`: writes and searches vectors and metadata.
- `src/generation_service/agent.py`: RAG tool, model-agent setup, query execution, and source-page reconstruction.
- `src/generation_service/app.py`: FastAPI endpoints, including `/query` and document upload.

## Main libraries and what they do

| Library | Role in this project |
|---|---|
| FastAPI | Defines the HTTP API endpoints for querying, uploads, document/vector operations, health, and UI access. |
| Uvicorn | Runs the FastAPI ASGI application. |
| Boto3 | Calls AWS services used by the app: S3, SQS, Bedrock clients/configuration, and S3 Vectors APIs. |
| Google Gen AI SDK (`google-genai`) | Calls Gemini Embedding 2 for page-image, text-query, and multimodal embeddings. |
| LangChain core / LangChain agents | Provides message and tool abstractions and creates the model agent with the retrieval tool. |
| `langchain-google-genai` | Integrates Gemini chat models for answer generation. |
| `langchain-aws` | Integrates Amazon Bedrock Converse models for answer generation. |
| LangGraph SQLite checkpoint package | Persists agent conversation checkpoints using SQLite. |
| Pillow (`PIL`) | Represents and transforms rendered page images and attached user images. |
| `pdf2image` | Renders PDF pages into images for page-level embedding and later source-page display. |
| `pypdf` | Reads PDF pages and extracts page text/metadata where available. |
| Pydantic | Defines and validates API request and response data models. |
| `python-dotenv` | Loads local configuration from `.env` files. |
| Python `sqlite3` | Provides the SQLite connection used by the agent checkpoint saver. |

`faiss-cpu`, `langchain-community`, `langsmith`, `rich`, and other dependencies appear in the project manifest for demos, experiments, or supporting workflows. Do not describe them as part of the production S3 Vectors request path unless you are discussing the relevant notebook or module specifically.
