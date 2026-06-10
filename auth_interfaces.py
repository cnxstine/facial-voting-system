from abc import ABC, abstractmethod

class AbstractAuthenticationMethod(ABC):
    """
    Abstract Base Class defining the contract for any authentication method
    integrated into the voting system. This decouples the voting engine from
    the specific details of facial recognition, enabling future extensions
    like RFID cards, biometric fingerprint scanners, or PIN entries.
    """

    @abstractmethod
    def initialize(self) -> bool:
        """
        Performs setup/initialization of the sensor, camera, or hardware.
        Returns:
            bool: True if setup succeeded, False otherwise.
        """
        pass

    @abstractmethod
    def start_auth(self, voter_id: str = None) -> bool:
        """
        Signals the authentication backend to start verifying a voter.
        This changes the internal state to active/authenticating.
        
        Args:
            voter_id (str, optional): The expected voter ID if doing 1:1 validation,
                                      or None for 1:N recognition.
        Returns:
            bool: True if authentication process started, False otherwise.
        """
        pass

    @abstractmethod
    def reset(self) -> None:
        """
        Resets the authentication module state back to IDLE.
        """
        pass

    @abstractmethod
    def get_status(self) -> dict:
        """
        Returns the current state and diagnostics of the authentication service.
        Returns:
            dict: Containing keys like 'status', 'stage', 'metrics', etc.
        """
        pass
