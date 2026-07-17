from auto_test.common.port import CommandExecutorPort as TravelSurveyPort, SerialCommandClient
from auto_test.common.port import CommandExecutorPort


def port_is_connected(port: CommandExecutorPort | None) -> bool:
    if port is None:
        return False
    return port.is_connected()


__all__ = ["TravelSurveyPort", "SerialCommandClient", "port_is_connected"]
