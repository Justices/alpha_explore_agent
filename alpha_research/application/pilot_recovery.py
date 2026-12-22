from alpha_research.orchestration.recovery.contracts import RecoveryError

class SavedPilotAttribution:
    def attribute_saved_batch(self, batch, result):
        raise RecoveryError("saved Pilot batch attribution is missing")
