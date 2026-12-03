import type { ConditionNode, LeafCondition, Rule } from "../types";

export function formatLeafEnglish(leaf: LeafCondition): string {
  const val = Array.isArray(leaf.value) ? leaf.value.join(", ") : String(leaf.value);
  switch (leaf.op) {
    case "==":
      return `${leaf.field} equals ${val}`;
    case "!=":
      return `${leaf.field} does not equal ${val}`;
    case ">":
      return `${leaf.field} is strictly greater than ${val}`;
    case ">=":
      return `${leaf.field} is at least ${val}`;
    case "<":
      return `${leaf.field} is strictly less than ${val}`;
    case "<=":
      return `${leaf.field} is at most ${val}`;
    case "in":
      return `${leaf.field} is in [${val}]`;
    case "not_in":
      return `${leaf.field} is not in [${val}]`;
  }
}

export function conditionToEnglish(node: ConditionNode): string {
  if ("field" in node) {
    return formatLeafEnglish(node);
  }
  if ("all" in node) {
    return `(${node.all.map(conditionToEnglish).join(" AND ")})`;
  }
  if ("any" in node) {
    return `(${node.any.map(conditionToEnglish).join(" OR ")})`;
  }
  return `NOT (${conditionToEnglish(node.not)})`;
}

export function ruleToPlainEnglish(rule: Rule): string {
  const actionPhrase =
    rule.then.action === "REQUIRE_AFA"
      ? "require Additional Factor of Authentication (REQUIRE_AFA)"
      : "process without Additional Factor of Authentication (NO_AFA)";
  return `Rule ${rule.rule_id} v${rule.version} will ${actionPhrase} when ${conditionToEnglish(rule.when)}.`;
}

export function extractLeafConditions(node: ConditionNode, prefix = "when"): Array<{ path: string; leaf: LeafCondition; text: string }> {
  if ("field" in node) {
    return [{ path: prefix, leaf: node, text: formatLeafEnglish(node) }];
  }
  if ("all" in node) {
    return node.all.flatMap((child, idx) => extractLeafConditions(child, `${prefix}.all[${idx}]`));
  }
  if ("any" in node) {
    return node.any.flatMap((child, idx) => extractLeafConditions(child, `${prefix}.any[${idx}]`));
  }
  return extractLeafConditions(node.not, `${prefix}.not`);
}

export interface DiffLine {
  kind: "same" | "removed" | "added";
  text: string;
}

export function computeSideBySideDiff(
  oldText: string,
  newText: string
): { left: DiffLine[]; right: DiffLine[] } {
  const oldLines = oldText.split("\n");
  const newLines = newText.split("\n");
  const m = oldLines.length;
  const n = newLines.length;

  const dp: number[][] = Array.from({ length: m + 1 }, () => Array<number>(n + 1).fill(0));
  for (let i = m - 1; i >= 0; i -= 1) {
    for (let j = n - 1; j >= 0; j -= 1) {
      if (oldLines[i] === newLines[j]) {
        dp[i][j] = 1 + dp[i + 1][j + 1];
      } else {
        dp[i][j] = Math.max(dp[i + 1][j], dp[i][j + 1]);
      }
    }
  }

  const left: DiffLine[] = [];
  const right: DiffLine[] = [];
  let i = 0;
  let j = 0;

  while (i < m && j < n) {
    if (oldLines[i] === newLines[j]) {
      left.push({ kind: "same", text: oldLines[i] });
      right.push({ kind: "same", text: newLines[j] });
      i += 1;
      j += 1;
    } else if (dp[i + 1][j] >= dp[i][j + 1]) {
      left.push({ kind: "removed", text: oldLines[i] });
      i += 1;
    } else {
      right.push({ kind: "added", text: newLines[j] });
      j += 1;
    }
  }
  while (i < m) {
    left.push({ kind: "removed", text: oldLines[i] });
    i += 1;
  }
  while (j < n) {
    right.push({ kind: "added", text: newLines[j] });
    j += 1;
  }

  return { left, right };
}
