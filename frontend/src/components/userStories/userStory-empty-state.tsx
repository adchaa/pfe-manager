import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Calendar, Plus } from "lucide-react"

interface UserStoryEmptyStateProps {
  isStudent: boolean
  onCreate: () => void
}

export function UserStoryEmptyState({ isStudent, onCreate }: UserStoryEmptyStateProps) {
  return (
    <Card>
      <CardContent className="flex flex-col items-center justify-center py-12">
        <Calendar className="h-12 w-12 text-muted-foreground mb-4" />
        <p className="text-gray-500 mb-4">No user stories in this sprint yet</p>
        {/* Seul un etudiant peut creer une user story (roleGuard ETUDIANT cote backend) */}
        {isStudent && (
          <Button variant="outline" onClick={onCreate}>
            <Plus className="mr-2 h-4 w-4" />
            Create first user story
          </Button>
        )}
      </CardContent>
    </Card>
  )
}
