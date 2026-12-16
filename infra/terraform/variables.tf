variable "project_id" {
  description = "GCP Project ID hosting AegisOps."
  type        = string
}

variable "billing_account_id" {
  description = "GCP Billing Account ID for budget alerts (optional if budget disabled)."
  type        = string
  default     = ""
}

variable "region" {
  description = "Primary GCP region."
  type        = string
  default     = "us-central1"
}

variable "monthly_budget_usd" {
  description = "Monthly spending cap in USD for billing alerts."
  type        = number
  default     = 25
}

variable "api_image" {
  description = "Container image URI for api-service."
  type        = string
}

variable "worker_image" {
  description = "Container image URI for agent-worker."
  type        = string
}

variable "gemini_model" {
  description = "Configured Gemini model ID on Vertex AI."
  type        = string
  default     = "gemini-3.8-flash"
}

variable "gemini_embedding_model" {
  description = "Configured Gemini embedding model ID on Vertex AI."
  type        = string
  default     = "gemini-embedding-001"
}

variable "azure_openai_base_url" {
  description = "Azure OpenAI v1 data-plane base URL."
  type        = string
  default     = ""
}

variable "azure_openai_deployment" {
  description = "Azure OpenAI fallback deployment name."
  type        = string
  default     = "gpt-5.4-mini"
}

variable "sweeper_api_key" {
  description = "Ingest API key header sent by Cloud Scheduler to /v1/internal/outbox/sweep."
  type        = string
  default     = ""
  sensitive   = true
}
