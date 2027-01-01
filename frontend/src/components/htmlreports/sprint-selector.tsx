import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import type { Sprint } from "@/types/sprint.types"
import { Label } from "@/components/ui/label"

interface SprintSelectorProps {
  sprints: Sprint[]
  selectedSprintId: string
  onSelect: (sprintId: string) => void
}

export function SprintSelector({
  sprints,
  selectedSprintId,
  onSelect,
}: SprintSelectorProps) {
  return (
    <div className="bg-card p-4 rounded-lg border">
      <Label htmlFor="sprint-select" className="mb-2 block">
        Select Sprint
      </Label>
      <Select value={selectedSprintId} onValueChange={onSelect}>
        <SelectTrigger id="sprint-select" className="w-full sm:w-[300px]">
          <SelectValue placeholder="Choose a sprint" />
        </SelectTrigger>
        <SelectContent>
          {sprints.map((sprint) => (
            <SelectItem key={sprint._id} value={sprint._id}>
              Sprint {sprint.order}: {sprint.title}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  )
}
