// What comes after the first camera and the first model, or null when there is a pipeline already.
export function nextStep({ cameras, models, pipelines }) {
  if (!cameras?.length || !models || pipelines?.length !== 0) return null;
  return models.length === 0 ? { text: "add a model", href: "#/models" } : { text: "create a pipeline", href: "#/pipelines" };
}
