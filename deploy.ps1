$ErrorActionPreference = "Stop"

# Configuration
$ProjectId = $env:PROJECT_ID
if (-not $ProjectId) {
    $ProjectId = (gcloud config get-value project 2>$null)
    if (-not $ProjectId) {
        Write-Error "PROJECT_ID environment variable is not set and no active gcloud project was found."
        exit 1
    }
}

$Region = if ($env:REGION) { $env:REGION } else { "us-central1" }
$BucketName = if ($env:BUCKET_NAME) { $env:BUCKET_NAME } else { "$ProjectId-document-pipeline-ingest" }
$TopicName = if ($env:TOPIC_NAME) { $env:TOPIC_NAME } else { "document-pipeline-uploads" }
$DatasetName = if ($env:DATASET_NAME) { $env:DATASET_NAME } else { "document_processing" }
$TableName = if ($env:TABLE_NAME) { $env:TABLE_NAME } else { "metadata" }
$ServiceName = if ($env:SERVICE_NAME) { $env:SERVICE_NAME } else { "document-processor" }
$SubscriptionName = if ($env:SUBSCRIPTION_NAME) { $env:SUBSCRIPTION_NAME } else { "document-processor-sub" }

Write-Host "============================================================"
Write-Host "Deploying Serverless Event-Driven Document Processing Pipeline (PowerShell)"
Write-Host "Project: $ProjectId"
Write-Host "Region:  $Region"
Write-Host "Bucket:  $BucketName"
Write-Host "Topic:   $TopicName"
Write-Host "Dataset: $DatasetName"
Write-Host "Table:   $TableName"
Write-Host "Service: $ServiceName"
Write-Host "Sub:     $SubscriptionName"
Write-Host "============================================================"

# Enable APIs
Write-Host "Enabling GCP APIs..."
gcloud services enable `
  run.googleapis.com `
  pubsub.googleapis.com `
  storage.googleapis.com `
  bigquery.googleapis.com `
  artifactregistry.googleapis.com

# Create GCS Bucket
Write-Host "Creating GCS Bucket (if not exists)..."
$bucketExists = $true
try {
    gcloud storage buckets describe gs://$BucketName *>$null
} catch {
    $bucketExists = $false
}

if (-not $bucketExists) {
    gcloud storage buckets create gs://$BucketName --location=$Region
} else {
    Write-Host "Bucket gs://$BucketName already exists."
}

# Create BigQuery Dataset and Table
Write-Host "Creating BigQuery Dataset and Table..."
$datasetExists = $true
try {
    bq show $DatasetName *>$null
} catch {
    $datasetExists = $false
}
if (-not $datasetExists) {
    bq mk --location=$Region --dataset "$($ProjectId):$($DatasetName)"
}

$tableExists = $true
try {
    bq show "$($DatasetName).$($TableName)" *>$null
} catch {
    $tableExists = $false
}
if (-not $tableExists) {
    bq mk --table "$($ProjectId):$($DatasetName).$($TableName)" `
      "filename:STRING,bucket:STRING,size:INTEGER,content_type:STRING,word_count:INTEGER,tags:STRING:REPEATED,ocr_text_preview:STRING,process_timestamp:TIMESTAMP"
}

# Create Pub/Sub Topic
Write-Host "Creating Pub/Sub Topic (if not exists)..."
$topicExists = $true
try {
    gcloud pubsub topics describe $TopicName *>$null
} catch {
    $topicExists = $false
}
if (-not $topicExists) {
    gcloud pubsub topics create $TopicName
} else {
    Write-Host "Topic $TopicName already exists."
}

# Authorize GCS to publish to the Pub/Sub topic
Write-Host "Setting up GCS Pub/Sub publisher permissions..."
$ProjectNumber = (gcloud projects describe $ProjectId --format="value(projectNumber)")
$GcsServiceAccount = "service-$ProjectNumber@gs-project-accounts.iam.gserviceaccount.com"

gcloud pubsub topics add-iam-policy-binding $TopicName `
  --member="serviceAccount:$GcsServiceAccount" `
  --role="roles/pubsub.publisher"

# Create GCS Bucket Notifications
Write-Host "Creating GCS Notification configuration..."
$notifications = gcloud storage buckets notifications list "gs://$BucketName" 2>&1
$notificationConfigured = $notifications -match $TopicName
if (-not $notificationConfigured) {
    gcloud storage buckets notifications create "gs://$BucketName" --topic=$TopicName
} else {
    Write-Host "Notification configuration for topic $TopicName already exists on gs://$BucketName."
}

# Deploy Python Flask App to Cloud Run
Write-Host "Deploying Python Flask App to Cloud Run..."
gcloud run deploy $ServiceName `
  --source=. `
  --region=$Region `
  --allow-unauthenticated `
  --set-env-vars BIGQUERY_DATASET=$DatasetName,BIGQUERY_TABLE=$TableName

# Get Cloud Run service URL
$ServiceUrl = (gcloud run services describe $ServiceName --region=$Region --format="value(status.url)")
Write-Host "Service deployed successfully at $ServiceUrl"

# Create Pub/Sub Push Subscription to Cloud Run Service
Write-Host "Creating Pub/Sub Push Subscription..."
$subExists = $true
try {
    gcloud pubsub subscriptions describe $SubscriptionName *>$null
} catch {
    $subExists = $false
}
if (-not $subExists) {
    gcloud pubsub subscriptions create $SubscriptionName `
      --topic=$TopicName `
      --push-endpoint=$ServiceUrl
} else {
    gcloud pubsub subscriptions update $SubscriptionName `
      --push-endpoint=$ServiceUrl
}

Write-Host "============================================================"
Write-Host "Deployment completed successfully!"
Write-Host "You can now upload files to gs://$BucketName to process them."
Write-Host "============================================================"
