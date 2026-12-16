# =============================================================================
# AegisOps GCP Infrastructure (Terraform)
# Security & Cost Defaults:
#   - Private Cloud Run services (IAM authenticated, NO allUsers bindings)
#   - min_instance_count = 0 (scale-to-zero)
#   - Vertex AI via Service Account ADC (no static GCP keys)
#   - Secrets stored in Secret Manager (Neon DB URL, Upstash Redis URL, Azure API key)
#   - Pub/Sub Push with OIDC + Dead-Letter Queue (max_delivery_attempts = 5)
#   - Billing budget alerts at 50%, 90%, and 100% of monthly cap
# =============================================================================

locals {
  labels = {
    app        = "aegis-ops"
    managed_by = "terraform"
  }
}

# --- Enable Required APIs ---
resource "google_project_service" "apis" {
  for_each = toset([
    "run.googleapis.com",
    "pubsub.googleapis.com",
    "firestore.googleapis.com",
    "storage.googleapis.com",
    "artifactregistry.googleapis.com",
    "secretmanager.googleapis.com",
    "cloudscheduler.googleapis.com",
    "aiplatform.googleapis.com",
    "cloudtrace.googleapis.com",
    "billingbudgets.googleapis.com",
  ])
  service            = each.value
  disable_on_destroy = false
}

# --- Artifact Registry ---
resource "google_artifact_registry_repository" "containers" {
  location      = var.region
  repository_id = "aegis-ops"
  format        = "DOCKER"
  labels        = local.labels
  depends_on    = [google_project_service.apis]
}

# --- GCS Bucket for Runbooks & Eval Artifacts ---
resource "google_storage_bucket" "runbooks" {
  name                        = "${var.project_id}-aegis-runbooks"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  labels                      = local.labels
  depends_on                  = [google_project_service.apis]
}

# --- Firestore Native (Episodic Incident Memory, Free Tier Eligible) ---
resource "google_firestore_database" "memory" {
  name        = "(default)"
  location_id = var.region
  type        = "FIRESTORE_NATIVE"
  depends_on  = [google_project_service.apis]
}

# --- Secret Manager (External Credentials Only) ---
resource "google_secret_manager_secret" "secrets" {
  for_each = toset([
    "aegis-database-url",
    "aegis-redis-url",
    "aegis-azure-openai-api-key",
    "aegis-api-ingest-key",
    "aegis-api-approver-key",
    "aegis-api-webhook-hmac-secret",
  ])
  secret_id = each.value
  labels    = local.labels
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

# --- Least-Privilege Service Accounts ---
resource "google_service_account" "api_sa" {
  account_id   = "aegis-api-sa"
  display_name = "AegisOps API Service Account"
}

resource "google_service_account" "worker_sa" {
  account_id   = "aegis-worker-sa"
  display_name = "AegisOps Agent Worker Service Account"
}

resource "google_service_account" "pubsub_invoker_sa" {
  account_id   = "aegis-pubsub-invoker-sa"
  display_name = "AegisOps Pub/Sub Push OIDC Invoker"
}

resource "google_service_account" "scheduler_sa" {
  account_id   = "aegis-scheduler-sa"
  display_name = "AegisOps Cloud Scheduler Outbox Sweeper"
}

# IAM: Worker accesses Vertex AI (ADC), Firestore, GCS, Pub/Sub, Cloud Trace, Secrets
resource "google_project_iam_member" "worker_roles" {
  for_each = toset([
    "roles/aiplatform.user",
    "roles/datastore.user",
    "roles/storage.objectViewer",
    "roles/pubsub.publisher",
    "roles/cloudtrace.agent",
    "roles/secretmanager.secretAccessor",
  ])
  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.worker_sa.email}"
}

# IAM: API publishes to Pub/Sub, exports traces, reads secrets
resource "google_project_iam_member" "api_roles" {
  for_each = toset([
    "roles/pubsub.publisher",
    "roles/cloudtrace.agent",
    "roles/secretmanager.secretAccessor",
  ])
  project = var.project_id
  role    = each.value
  member  = "serviceAccount:${google_service_account.api_sa.email}"
}

# --- Cloud Run: api-service (Private IAM, Scale-to-Zero) ---
resource "google_cloud_run_v2_service" "api_service" {
  name     = "aegis-api-service"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"
  labels   = local.labels

  template {
    service_account = google_service_account.api_sa.email
    timeout         = "60s"

    scaling {
      min_instance_count = 0
      max_instance_count = 2
    }

    containers {
      image = var.api_image
      ports {
        container_port = 8000
      }
      env {
        name  = "APP_ENV"
        value = "production"
      }
      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "PUBSUB_EMULATOR_HOST"
        value = ""
      }
      env {
        name = "DATABASE_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.secrets["aegis-database-url"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "REDIS_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.secrets["aegis-redis-url"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "API_INGEST_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.secrets["aegis-api-ingest-key"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "API_APPROVER_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.secrets["aegis-api-approver-key"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "API_WEBHOOK_HMAC_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.secrets["aegis-api-webhook-hmac-secret"].secret_id
            version = "latest"
          }
        }
      }
    }
  }

  depends_on = [google_project_service.apis]
}

# --- Cloud Run: agent-worker (Private IAM, Scale-to-Zero, Timeout >= Ack Deadline) ---
resource "google_cloud_run_v2_service" "agent_worker" {
  name     = "aegis-agent-worker"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_INTERNAL_ONLY"
  labels   = local.labels

  template {
    service_account = google_service_account.worker_sa.email
    timeout         = "360s"

    scaling {
      min_instance_count = 0
      max_instance_count = 2
    }

    containers {
      image = var.worker_image
      ports {
        container_port = 8001
      }
      env {
        name  = "APP_ENV"
        value = "production"
      }
      env {
        name  = "LLM_MODE"
        value = "live"
      }
      env {
        name  = "GOOGLE_GENAI_USE_VERTEXAI"
        value = "TRUE"
      }
      env {
        name  = "GCP_PROJECT_ID"
        value = var.project_id
      }
      env {
        name  = "GOOGLE_CLOUD_LOCATION"
        value = var.region
      }
      env {
        name  = "PUBSUB_EMULATOR_HOST"
        value = ""
      }
      env {
        name  = "FIRESTORE_EMULATOR_HOST"
        value = ""
      }
      env {
        name  = "STORAGE_EMULATOR_HOST"
        value = ""
      }
      env {
        name  = "GEMINI_MODEL"
        value = var.gemini_model
      }
      env {
        name  = "GEMINI_EMBEDDING_MODEL"
        value = var.gemini_embedding_model
      }
      env {
        name  = "AZURE_OPENAI_BASE_URL"
        value = var.azure_openai_base_url
      }
      env {
        name  = "AZURE_OPENAI_DEPLOYMENT"
        value = var.azure_openai_deployment
      }
      env {
        name = "AZURE_OPENAI_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.secrets["aegis-azure-openai-api-key"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "DATABASE_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.secrets["aegis-database-url"].secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "REDIS_URL"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.secrets["aegis-redis-url"].secret_id
            version = "latest"
          }
        }
      }
    }
  }

  depends_on = [google_project_service.apis]
}

# Allow ONLY Pub/Sub OIDC invoker to call agent-worker
resource "google_cloud_run_v2_service_iam_member" "pubsub_invokes_worker" {
  name     = google_cloud_run_v2_service.agent_worker.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.pubsub_invoker_sa.email}"
}

# Allow Cloud Scheduler to invoke api-service outbox sweeper
resource "google_cloud_run_v2_service_iam_member" "scheduler_invokes_api" {
  name     = google_cloud_run_v2_service.api_service.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler_sa.email}"
}

# --- Pub/Sub Topics, OIDC Push Subscriptions & Dead-Letter Queue ---
resource "google_pubsub_topic" "incidents_created" {
  name       = "incidents-created"
  labels     = local.labels
  depends_on = [google_project_service.apis]
}

resource "google_pubsub_topic" "incident_approved" {
  name       = "incident-approved"
  labels     = local.labels
  depends_on = [google_project_service.apis]
}

resource "google_pubsub_topic" "incidents_dlq" {
  name       = "incidents-dlq"
  labels     = local.labels
  depends_on = [google_project_service.apis]
}

resource "google_pubsub_subscription" "incidents_worker_sub" {
  name                 = "incidents-worker-sub"
  topic                = google_pubsub_topic.incidents_created.id
  ack_deadline_seconds = 300

  push_config {
    push_endpoint = "${google_cloud_run_v2_service.agent_worker.uri}/v1/pubsub/incidents"
    oidc_token {
      service_account_email = google_service_account.pubsub_invoker_sa.email
    }
  }

  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.incidents_dlq.id
    max_delivery_attempts = 5
  }

  retry_policy {
    minimum_backoff = "10s"
    maximum_backoff = "300s"
  }
}

resource "google_pubsub_subscription" "incident_executor_sub" {
  name                 = "incident-executor-sub"
  topic                = google_pubsub_topic.incident_approved.id
  ack_deadline_seconds = 120

  push_config {
    push_endpoint = "${google_cloud_run_v2_service.agent_worker.uri}/v1/pubsub/approved"
    oidc_token {
      service_account_email = google_service_account.pubsub_invoker_sa.email
    }
  }

  dead_letter_policy {
    dead_letter_topic     = google_pubsub_topic.incidents_dlq.id
    max_delivery_attempts = 5
  }
}

resource "google_pubsub_subscription" "incidents_dlq_sub" {
  name                 = "incidents-dlq-sub"
  topic                = google_pubsub_topic.incidents_dlq.id
  ack_deadline_seconds = 60
}

# --- Cloud Scheduler: Outbox Sweeper (Every 2 Minutes) ---
resource "google_cloud_scheduler_job" "outbox_sweeper" {
  name        = "aegis-outbox-sweeper"
  description = "Republishes any pending transactional outbox events."
  schedule    = "*/2 * * * *"
  region      = var.region

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.api_service.uri}/v1/internal/outbox/sweep"
    headers = {
      "X-API-Key" = var.sweeper_api_key
    }
    oidc_token {
      service_account_email = google_service_account.scheduler_sa.email
    }
  }

  depends_on = [google_project_service.apis]
}

# --- Billing Budget & Cost Alerts (50%, 90%, 100% of Cap) ---
resource "google_billing_budget" "monthly_cap" {
  count           = var.billing_account_id != "" ? 1 : 0
  billing_account = var.billing_account_id
  display_name    = "AegisOps Monthly Budget Cap ($${var.monthly_budget_usd})"

  budget_filter {
    projects = ["projects/${var.project_id}"]
  }

  amount {
    specified_amount {
      currency_code = "USD"
      units         = tostring(var.monthly_budget_usd)
    }
  }

  threshold_rules {
    threshold_percent = 0.5
  }
  threshold_rules {
    threshold_percent = 0.9
  }
  threshold_rules {
    threshold_percent = 1.0
  }
}
