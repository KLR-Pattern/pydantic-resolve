class ResolverTargetAttrNotFound(Exception):
    pass

class LoaderFieldNotProvidedError(Exception):
    pass

class MissingAnnotationError(Exception):
    pass

class MissingMetadataError(Exception):
    """Raised when a model instance is encountered at runtime whose class was not
    scanned from the root annotation (e.g. it sits behind an untyped `list` field)."""
    pass

class GlobalLoaderFieldOverlappedError(Exception):
    pass

class MissingCollector(Exception):
    pass

class LoaderContextNotProvidedError(Exception):
    """Raised when a DataLoader requires context but Resolver doesn't provide one."""
    pass