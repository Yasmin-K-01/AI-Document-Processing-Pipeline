import base64
import json
import logging
import os
import re
from datetime import datetime

from flask import Flask, request, jsonify
from google.cloud import storage
from google.cloud import bigquery

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)

# Initialize GCP clients
# These clients automatically look for application default credentials
# and project configurations in Cloud Run environment.
try:
    storage_client = storage.Client()
    bigquery_client = bigquery.Client()
except Exception as e:
    logger.warning(f"Could not initialize GCP clients (normal during local testing without credentials): {e}")
    storage_client = None
    bigquery_client = None

# Configuration
DATASET_ID = os.environ.get("BIGQUERY_DATASET", "document_processing")
TABLE_ID = os.environ.get("BIGQUERY_TABLE", "metadata")

# List of common keywords we can extract as tags from text
COMMON_KEYWORDS = {
    "invoice", "receipt", "report", "urgent", "confidential", 
    "meeting", "resume", "contract", "agreement", "budget", 
    "schedule", "proposal", "analytics", "design", "feedback"
}

def extract_tags_and_metrics(text):
    """
    Analyzes text to count words and extract keywords as tags.
    """
    # Clean text to alphanumeric and spaces
    words = re.findall(r'\b\w+\b', text.lower())
    word_count = len(words)
    
    # Extract tags: match common keywords or hashtags
    tags = set()
    for word in words:
        if word in COMMON_KEYWORDS:
            tags.add(word)
            
    # Also find explicit hashtags if any
    hashtags = re.findall(r'#(\w+)', text.lower())
    for tag in hashtags:
        tags.add(tag)
        
    # Default tags if none found
    if not tags:
        tags.add("general")
        tags.add("text")
        
    return word_count, list(tags)

@app.route("/", methods=["POST"])
def process_message():
    """
    Receives Pub/Sub Push messages containing GCS upload events.
    """
    envelope = request.get_json()
    if not envelope:
        msg = "No Pub/Sub message received"
        logger.error(msg)
        return jsonify({"error": msg}), 400

    if not isinstance(envelope, dict) or "message" not in envelope:
        msg = "Invalid Pub/Sub message format"
        logger.error(msg)
        return jsonify({"error": msg}), 400

    pubsub_message = envelope["message"]
    
    # Validate attributes
    attributes = pubsub_message.get("attributes", {})
    event_type = attributes.get("eventType")
    
    # Only process OBJECT_FINALIZE (uploads/creations)
    if event_type and event_type != "OBJECT_FINALIZE":
        logger.info(f"Skipping event type: {event_type}")
        return jsonify({"status": "ignored", "reason": f"Non-finalize event type: {event_type}"}), 200

    # Extract data payload
    data_payload = pubsub_message.get("data")
    if not data_payload:
        msg = "No data payload inside Pub/Sub message"
        logger.error(msg)
        return jsonify({"error": msg}), 400

    try:
        # Decode base64 GCS event data
        decoded_data = base64.b64decode(data_payload).decode("utf-8")
        gcs_event = json.loads(decoded_data)
        logger.info(f"Decoded GCS event payload: {gcs_event}")
    except Exception as e:
        msg = f"Failed to decode base64 payload: {e}"
        logger.error(msg)
        return jsonify({"error": msg}), 400

    # Extract resource metadata
    filename = gcs_event.get("name")
    bucket_name = gcs_event.get("bucket")
    size_str = gcs_event.get("size", "0")
    content_type = gcs_event.get("contentType", "application/octet-stream")

    if not filename or not bucket_name:
        msg = "Missing bucket name or filename in GCS event details"
        logger.error(msg)
        return jsonify({"error": msg}), 400

    logger.info(f"Processing file: gs://{bucket_name}/{filename} (Size: {size_str} bytes, Type: {content_type})")

    try:
        # Step 1: Download GCS object content and perform simulated OCR / Text extraction
        is_text_file = filename.endswith(".txt") or content_type.startswith("text/")
        
        if is_text_file:
            logger.info("Processing as text file...")
            if storage_client:
                bucket = storage_client.bucket(bucket_name)
                blob = bucket.blob(filename)
                file_content = blob.download_as_text(encoding="utf-8")
            else:
                file_content = "This is a local mock text file content containing invoice and urgent items."
            
            word_count, tags = extract_tags_and_metrics(file_content)
            ocr_text_preview = file_content[:300]
        else:
            logger.info("Processing as non-text binary file (Simulating OCR)...")
            # For non-text, we simulate OCR
            word_count = int(size_str) // 100 if size_str.isdigit() and int(size_str) > 0 else 150
            if word_count < 10:
                word_count = 10
            elif word_count > 1000:
                word_count = 1000
                
            tags = ["scanned", "binary"]
            ext = filename.split(".")[-1].lower() if "." in filename else None
            if ext:
                tags.append(ext)
            
            ocr_text_preview = f"[Simulated OCR Preview for binary file {filename}] Extracted 2 pages of scanned document content."

        # Step 2: Stream Metadata record to BigQuery
        project_id = bigquery_client.project if bigquery_client else "mock-project"
        table_ref = f"{project_id}.{DATASET_ID}.{TABLE_ID}"
        
        row_to_insert = {
            "filename": filename,
            "bucket": bucket_name,
            "size": int(size_str) if size_str.isdigit() else 0,
            "content_type": content_type,
            "word_count": word_count,
            "tags": tags,
            "ocr_text_preview": ocr_text_preview,
            "process_timestamp": datetime.utcnow().isoformat()
        }

        logger.info(f"Streaming row to BigQuery ({table_ref}): {row_to_insert}")
        
        if bigquery_client:
            errors = bigquery_client.insert_rows_json(table_ref, [row_to_insert])
            if errors:
                logger.error(f"BigQuery insertion failed with errors: {errors}")
                raise Exception(f"BigQuery insert errors: {errors}")
            logger.info("Row successfully inserted into BigQuery.")
        else:
            logger.info("Mock BigQuery write: Successful (local run)")

        return jsonify({"status": "success", "processed_file": filename}), 200

    except Exception as e:
        logger.exception(f"Error occurred while processing document: {e}")
        # Return HTTP 500 to signal Pub/Sub to retry the delivery
        return jsonify({"error": str(e)}), 500

if __name__ == "__main__":
    # Local test execution
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=True)
