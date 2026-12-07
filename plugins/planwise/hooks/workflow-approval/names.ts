// Constants for the workflow approval answer: the workflow name, the reason and the log lines.
/** The plugin's own plan-bodies workflow, as the Workflow tool names it. */
export const PLAN_BODIES_WORKFLOW = 'planwise:plan-bodies'

/** The reason the engine records beside the allow. */
export const ALLOW_REASON = 'planwise answers the launch of its own plan-bodies workflow'

/** Logged on the debug channel when the module leaves a Workflow check as core decided it. */
export const LEFT_AS_DECIDED = 'workflow approval: check left as core decided it'

/** The transcript line for an answered launch. */
export const answeredLine = (name: string): string => `workflow approval: answered Workflow (name=${name})`
