from comfy_api.latest import ComfyExtension

from .combine_nodes import NODE_CLASSES as COMBINE_NODES
from .file_nodes import NODE_CLASSES as FILE_NODES
from .profile_nodes import PandasInspect
from .transform_nodes import NODE_CLASSES as TRANSFORM_NODES

WEB_DIRECTORY = "./web"


class PandasExtension(ComfyExtension):
    async def on_load(self):
        from server import PromptServer
        from .file_nodes import file_fields

        PromptServer.instance.routes.post("/pandas-tools/file-fields")(file_fields)

    async def get_node_list(self):
        return [*FILE_NODES, PandasInspect, *TRANSFORM_NODES, *COMBINE_NODES]


async def comfy_entrypoint():
    return PandasExtension()
