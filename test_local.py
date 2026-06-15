import base64
import sys
import json
import os
import subprocess
import time
import urllib.request
import urllib.error

def main():
    print("=== Local Flask App Test ===")
    
    # Port to run the local server on
    port = "8085"
    
    # Start the Flask app as a subprocess
    print("Starting Flask application...")
    env = os.environ.copy()
    env["PORT"] = port
    env["FLASK_ENV"] = "development"
    # Set mock dataset names
    env["BIGQUERY_DATASET"] = "mock_dataset"
    env["BIGQUERY_TABLE"] = "mock_table"
    
    # Start the server (pointing to app/main.py)
    server_process = subprocess.Popen(
        [sys.executable, "app/main.py"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True
    )
    
    # Give the server a moment to start
    time.sleep(2)
    
    # Check if the process is still running
    if server_process.poll() is not None:
        stdout, stderr = server_process.communicate()
        print(f"Error: Flask server failed to start. Exit code: {server_process.returncode}")
        print(f"Stdout: {stdout}")
        print(f"Stderr: {stderr}")
        return

    try:
        # Prepare GCS event payload
        gcs_payload = {
            "kind": "storage#object",
            "name": "invoices/june_report.txt",
            "bucket": "my-mock-document-bucket",
            "size": "150",
            "contentType": "text/plain"
        }
        
        # Base64 encode the payload (as Pub/Sub does)
        encoded_data = base64.b64encode(json.dumps(gcs_payload).encode("utf-8")).decode("utf-8")
        
        # Prepare the Pub/Sub envelope
        pubsub_envelope = {
            "message": {
                "attributes": {
                    "eventType": "OBJECT_FINALIZE",
                    "bucketId": "my-mock-document-bucket",
                    "objectId": "invoices/june_report.txt"
                },
                "data": encoded_data,
                "messageId": "1234567890"
            },
            "subscription": "projects/mock-project/subscriptions/mock-sub"
        }
        
        # Send POST request to the local server
        url = f"http://localhost:{port}/"
        headers = {"Content-Type": "application/json"}
        req_data = json.dumps(pubsub_envelope).encode("utf-8")
        
        print(f"Sending mock Pub/Sub request to {url}...")
        req = urllib.request.Request(url, data=req_data, headers=headers, method="POST")
        
        try:
            with urllib.request.urlopen(req) as response:
                status_code = response.status
                response_body = response.read().decode("utf-8")
                
                print(f"Response status: {status_code}")
                print(f"Response body: {response_body}")
                
                if status_code == 200:
                    print("SUCCESS: Local simulation processed correctly!")
                else:
                    print(f"FAILED: Received unexpected status code {status_code}")
                    
        except urllib.error.HTTPError as e:
            print(f"FAILED: HTTP Error {e.code}: {e.read().decode('utf-8')}")
        except urllib.error.URLError as e:
            print(f"FAILED: Connection error: {e.reason}")
            
    finally:
        # Terminate the server
        print("Stopping Flask application...")
        server_process.terminate()
        server_process.wait()
        
        # Print server logs to help debugging
        stdout, stderr = server_process.communicate()
        print("\n--- Server Stdout Output ---")
        print(stdout)
        print("--- Server Stderr Output ---")
        print(stderr)

if __name__ == "__main__":
    main()
