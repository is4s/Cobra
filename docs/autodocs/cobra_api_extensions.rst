.. _cobra-api-extensions:

Cobra API Extensions
====================

This module (``pntos.api.extensions``) contains extensions to the pntOS Cobra API. Use of these extensions is fully
optional and all should be considered experimental. API extensions are not guaranteed to be supported across
language boundaries, and no API extension may modify the core API in any way.

.. class:: ExtendedFusionEngineType

   Enumerates the union of fusion engines that exist in the core API as well as those added by the API extensions.
   Expands :class:`~pntos.api.FusionEngineType` to also include :class:`~pntos.api.extensions.MarkedFusionEngine`.

.. class:: ExtendedFusionStrategyType

   Enumerates the union of fusion strategies that exist in the core API as well as those added by the API extensions.
   Expands :class:`~pntos.api.FusionStrategyType` to also include :class:`~pntos.api.extensions.MarkedFusionStrategy`.

.. automodule:: pntos.api.extensions
   