output "api_service_url" {
  description = "Private IAM-authenticated Cloud Run URL for api-service."
  value       = google_cloud_run_v2_service.api_service.uri
}

output "agent_worker_url" {
  description = "Internal Cloud Run URL for agent-worker."
  value       = google_cloud_run_v2_service.agent_worker.uri
}

output "artifact_registry_repo" {
  description = "Artifact Registry repository for container images."
  value       = google_artifact_registry_repository.containers.name
}

output "runbooks_bucket" {
  description = "GCS bucket for operational runbooks."
  value       = google_storage_bucket.runbooks.name
}
