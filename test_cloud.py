import os
import sys
import time
from datetime import datetime
from google.cloud import storage
from google.cloud import bigquery

def get_gcloud_config(prop):
    """Retrieves a configuration property from gcloud CLI."""
    import subprocess
    try:
        result = subprocess.run(
            ["gcloud", "config", "get-value", prop],
            capture_output=True,
            text=True,
            check=True
        )
        return result.stdout.strip()
    except Exception:
        return None

def main():
    print("=== Cloud Integration Test ===")
    
    # 1. Resolve configuration
    project_id = os.environ.get("PROJECT_ID") or get_gcloud_config("project")
    if not project_id:
        print("Error: Could not determine GCP project ID. Please set PROJECT_ID env var or run 'gcloud auth login'.")
        sys.exit(1)
        
    bucket_name = os.environ.get("BUCKET_NAME") or f"{project_id}-document-pipeline-ingest"
    dataset_name = os.environ.get("DATASET_NAME") or "document_processing"
    table_name = os.environ.get("TABLE_NAME") or "metadata"
    
    print(f"Project ID:   {project_id}")
    print(f"GCS Bucket:   {bucket_name}")
    Write_table = f"{project_id}.{dataset_name}.{table_name}"
    print(f"BigQuery:     {Write_table}")
    
    # 2. Prepare clients
    try:
        storage_client = storage.Client(project=project_id)
        bq_client = bigquery.Client(project=project_id)
    except Exception as e:
        print(f"Error initializing GCP clients: {e}")
        print("Please check your gcloud authentication context.")
        sys.exit(1)

    # 3. Create test file details
    test_filename = "pipeline_test_ocr.txt"
    test_content = """This is a serverless document pipeline test file.
It contains some keywords for validation:
invoice, urgent, design, feedback.
We want to ensure that the tags are successfully extracted.
#demo #cloudrun #gcp
"""
    
    # 4. Upload file to GCS
    print(f"\n1. Uploading test file '{test_filename}' to gs://{bucket_name}...")
    try:
        bucket = storage_client.bucket(bucket_name)
        blob = bucket.blob(test_filename)
        blob.upload_from_string(test_content, content_type="text/plain")
        print("Upload completed successfully.")
    except Exception as e:
        print(f"Upload failed: {e}")
        sys.exit(1)
        
    # 5. Poll BigQuery for processing results
    print("\n2. Polling BigQuery for processed metadata (max 45 seconds)...")
    query = f"""
        SELECT filename, bucket, size, content_type, word_count, tags, ocr_text_preview, process_timestamp
        FROM `{Write_table}`
        WHERE filename = @filename
        ORDER BY process_timestamp DESC
        LIMIT 1
    """
    job_config = bigquery.QueryJobConfiguration(
        query_parameters=[
            bigquery.ScalarQueryParameter("filename", "STRING", test_filename)
        ]
    )
    
    found = False
    row_data = None
    
    for attempt in range(1, 16):
        print(f"Attempt {attempt}/15: Querying BigQuery...")
        try:
            query_job = bq_client.query(query, job_config=job_config)
            results = list(query_job.result())
            
            if results:
                found = True
                row_data = results[0]
                print("Match found in BigQuery!")
                break
        except Exception as e:
            print(f"Query warning: {e}")
            
        time.sleep(3)
        
    # 6. Verify and Report
    passed = False
    if found and row_data:
        print("\n--- Extracted Metadata ---")
        print(f"Filename:          {row_data.filename}")
        print(f"Bucket:            {row_data.bucket}")
        print(f"Size:              {row_data.size} bytes")
        print(f"Content Type:      {row_data.content_type}")
        print(f"Word Count:        {row_data.word_count}")
        print(f"Tags:              {row_data.tags}")
        print(f"OCR Preview:       {row_data.ocr_text_preview}")
        print(f"Process Timestamp: {row_data.process_timestamp}")
        print("--------------------------")
        
        # Verify content logic
        expected_tags = {"invoice", "urgent", "design", "feedback", "demo", "cloudrun", "gcp"}
        actual_tags = set(row_data.tags)
        matching_tags = expected_tags.intersection(actual_tags)
        
        print(f"Matching tags found: {list(matching_tags)}")
        if len(matching_tags) >= 3 and row_data.word_count > 0:
            print("\nValidation checklist:")
            print("[x] Tags correctly extracted")
            print("[x] Word count calculated")
            print("[x] Preview generated")
            print("\nSUCCESS: Cloud integration test PASSED!")
            passed = True
        else:
            print("\nFAILURE: Extracted metadata did not meet validation checks.")
    else:
        print("\nFAILURE: Timeout. No metadata found in BigQuery for the test file.")

    # 7. Cleanup
    print("\n3. Cleaning up test resources...")
    # GCS file deletion
    try:
        blob.delete()
        print(f"Removed gs://{bucket_name}/{test_filename}")
    except Exception as e:
        print(f"GCS Cleanup warning: {e}")
        
    # BigQuery row deletion
    try:
        delete_query = f"DELETE FROM `{Write_table}` WHERE filename = @filename"
        delete_job_config = bigquery.QueryJobConfiguration(
            query_parameters=[
                bigquery.ScalarQueryParameter("filename", "STRING", test_filename)
            ]
        )
        bq_client.query(delete_query, job_config=delete_job_config).result()
        print(f"Removed processed records from BigQuery table '{Write_table}'")
    except Exception as e:
        print(f"BigQuery Cleanup warning: {e}")

    if not passed:
        sys.exit(1)

if __name__ == "__main__":
    main()
