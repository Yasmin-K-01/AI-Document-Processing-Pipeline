#!/bin/bash
# Exit on any error
set -e

# Configuration (can be overridden by environment variables)
# If PROJECT_ID is not set, retrieve it from the active gcloud config
if [ -z "$PROJECT_ID" ]; then
  PROJECT_ID=$(gcloud config get-value project 2>/dev/null)
  if [ -z "$PROJECT_ID" ]; then
    echo "Error: PROJECT_ID environment variable is not set and no active gcloud project was found."
    exit 1
  fi
fi

REGION=${REGION:-us-central1}
BUCKET_NAME=${BUCKET_NAME:-$PROJECT_ID-document-pipeline-ingest}
TOPIC_NAME=${TOPIC_NAME:-document-pipeline-uploads}
DATASET_NAME=${DATASET_NAME:-document_processing}
TABLE_NAME=${TABLE_NAME:-metadata}
SERVICE_NAME=${SERVICE_NAME:-document-processor}
SUBSCRIPTION_NAME=${SUBSCRIPTION_NAME:-document-processor-sub}

echo "============================================================"
echo "Deploying Serverless Event-Driven Document Processing Pipeline"
echo "Project: $PROJECT_ID"
echo "Region:  $REGION"
echo "Bucket:  $BUCKET_NAME"
echo "Topic:   $TOPIC_NAME"
echo "Dataset: $DATASET_NAME"
echo "Table:   $TABLE_NAME"
echo "Service: $SERVICE_NAME"
echo "Sub:     $SUBSCRIPTION_NAME"
echo "============================================================"

# Enable APIs
echo "Enabling GCP APIs..."
gcloud services enable \
  run.googleapis.com \
  pubsub.googleapis.com \
  storage.googleapis.com \
  bigquery.googleapis.com \
  artifactregistry.googleapis.com

# Create GCS Bucket
echo "Creating GCS Bucket (if not exists)..."
if ! gcloud storage buckets describe gs://$BUCKET_NAME &>/dev/null; then
  gcloud storage buckets create gs://$BUCKET_NAME --location=$REGION
else
  echo "Bucket gs://$BUCKET_NAME already exists."
fi

# Create BigQuery Dataset and Table
echo "Creating BigQuery Dataset and Table..."
bq show $DATASET_NAME &>/dev/null || bq mk --location=$REGION --dataset $PROJECT_ID:$DATASET_NAME

bq show $DATASET_NAME.$TABLE_NAME &>/dev/null || bq mk --table $PROJECT_ID:$DATASET_NAME.$TABLE_NAME \
  filename:STRING,bucket:STRING,size:INTEGER,content_type:STRING,word_count:INTEGER,tags:STRING:REPEATED,ocr_text_preview:STRING,process_timestamp:TIMESTAMP

# Create Pub/Sub Topic
echo "Creating Pub/Sub Topic (if not exists)..."
if ! gcloud pubsub topics describe $TOPIC_NAME &>/dev/null; then
  gcloud pubsub topics create $TOPIC_NAME
else
  echo "Topic $TOPIC_NAME already exists."
fi

# Authorize GCS to publish to the Pub/Sub topic
echo "Setting up GCS Pub/Sub publisher permissions..."
PROJECT_NUMBER=$(gcloud projects describe $PROJECT_ID --format="value(projectNumber)")
GCS_SERVICE_ACCOUNT="service-$PROJECT_NUMBER@gs-project-accounts.iam.gserviceaccount.com"

gcloud pubsub topics add-iam-policy-binding $TOPIC_NAME \
  --member="serviceAccount:$GCS_SERVICE_ACCOUNT" \
  --role="roles/pubsub.publisher"

# Create GCS Bucket Notifications
echo "Creating GCS Notification configuration..."
# Check if notifications config is already set to avoid duplication
if ! gcloud storage buckets notifications list gs://$BUCKET_NAME 2>&1 | grep -q "$TOPIC_NAME"; then
  gcloud storage buckets notifications create gs://$BUCKET_NAME --topic=$TOPIC_NAME
else
  echo "Notification configuration for topic $TOPIC_NAME already exists on gs://$BUCKET_NAME."
fi

# Deploy Python Flask App to Cloud Run
echo "Deploying Python Flask App to Cloud Run..."
gcloud run deploy $SERVICE_NAME \
  --source=. \
  --region=$REGION \
  --allow-unauthenticated \
  --set-env-vars BIGQUERY_DATASET=$DATASET_NAME,BIGQUERY_TABLE=$TABLE_NAME

# Get Cloud Run service URL
SERVICE_URL=$(gcloud run services describe $SERVICE_NAME --region=$REGION --format="value(status.url)")
echo "Service deployed successfully at $SERVICE_URL"

# Create Pub/Sub Push Subscription to Cloud Run Service
echo "Creating Pub/Sub Push Subscription..."
if ! gcloud pubsub subscriptions describe $SUBSCRIPTION_NAME &>/dev/null; then
  gcloud pubsub subscriptions create $SUBSCRIPTION_NAME \
    --topic=$TOPIC_NAME \
    --push-endpoint=$SERVICE_URL
else
  # Update push endpoint if subscription exists
  gcloud pubsub subscriptions update $SUBSCRIPTION_NAME \
    --push-endpoint=$SERVICE_URL
fi

echo "============================================================"
echo "Deployment completed successfully!"
echo "You can now upload files to gs://$BUCKET_NAME to process them."
echo "============================================================"
